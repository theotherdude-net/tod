package collect

import (
	"bytes"
	"cmp"
	"encoding/json"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const (
	syslogInput     = 8192 // bytes examined per datagram
	syslogMessage   = 2048 // characters, the column width
	syslogAttribute = 512
	syslogPairs     = 32
	syslogBudget    = 6000 // bytes of attribute JSON, under the 8,192 the table allows
)

// Event is the stored form of one syslog datagram. Absent fields were not sent.
type Event struct {
	DeviceTime     *time.Time        `json:"device_time,omitempty"`
	DeviceTimeText string            `json:"device_time_text,omitempty"`
	Drift          *int              `json:"drift_seconds,omitempty"`
	Severity       *int              `json:"severity,omitempty"`
	Facility       *int              `json:"facility,omitempty"`
	Program        string            `json:"program,omitempty"`
	Message        string            `json:"message"`
	Truncated      bool              `json:"truncated,omitempty"`
	Attributes     map[string]string `json:"attributes,omitempty"`
}

type syslogParse struct {
	Event
	used int // bytes of attribute JSON so far
}

var (
	topicSeverity = map[string]int{"critical": 2, "error": 3, "warning": 4, "info": 6, "debug": 7}
	cefSeverity   = map[string]int{"low": 6, "medium": 4, "high": 3, "very-high": 2}
	cefKey        = regexp.MustCompile(`(?:^| )([A-Za-z][A-Za-z0-9_.]{0,31})=`)
	cefHeader     = strings.NewReplacer(`\|`, `|`, `\\`, `\`)
	cefValue      = strings.NewReplacer(`\=`, `=`, `\\`, `\`, `\n`, " ", `\r`, " ")
)

// ParseSyslog never fails. Input it cannot read becomes a message with no
// other fields. zone is the sender's zone when the operator knows it. A time
// without an offset is kept as text only when zone is nil. Nothing in the
// message decides which device or organization sent it.
func ParseSyslog(b []byte, received time.Time, zone *time.Location) Event {
	var e syslogParse
	if len(b) > syslogInput {
		b, e.Truncated = b[:syslogInput], true
	}
	text := clean(b)
	rest, priority := e.priority(text)
	if priority && strings.HasPrefix(rest, "1 ") && e.rfc5424(rest[2:], received) {
		return e.finish()
	}
	if i := strings.Index(rest, "CEF:0|"); i >= 0 && e.cef(rest[i+6:], priority) {
		e.header(strings.TrimSpace(rest[:i]), received, zone)
		return e.finish()
	}
	if priority {
		e.Message = e.header(rest, received, zone)
		// RouterOS with add-topics-string=yes puts its topic list first. A list
		// has a comma, so an ordinary first word is left alone. The priority
		// already gave the severity.
		if topics, message, found := strings.Cut(e.Message, " "); found &&
			strings.Contains(topics, ",") && isTopics(topics) {
			e.Program, e.Message = topics, message
		}
		return e.finish()
	}
	// RouterOS default format: topics, then the message.
	e.Message = text
	if topics, message, found := strings.Cut(text, " "); found && isTopics(topics) {
		e.Program, e.Message = topics, message
		e.topics(topics)
	}
	return e.finish()
}

// clean repairs UTF-8 and removes what must never reach a terminal or the
// database: NUL, control characters, and direction or line overrides.
func clean(b []byte) string {
	b = bytes.TrimRight(b, " \t\r\n")
	for _, c := range b {
		if c < ' ' || c >= 0x7f {
			return cleanRunes(b)
		}
	}
	return string(b)
}

func cleanRunes(b []byte) string {
	text := strings.ToValidUTF8(string(b), "\ufffd")
	text = strings.Map(func(r rune) rune {
		switch {
		case r == '\t' || r == '\n':
			return ' '
		case unicode.IsControl(r), r == '\ufeff', r == '\u2028', r == '\u2029',
			r >= '\u202a' && r <= '\u202e', r >= '\u2066' && r <= '\u2069':
			return -1
		default:
			return r
		}
	}, text)
	return strings.TrimRight(text, " ")
}

func limit(s string, n int) (string, bool) {
	if len(s) <= n {
		return s, false
	}
	for i := range s {
		if n == 0 {
			return s[:i], true
		}
		n--
	}
	return s, false
}

func (e *syslogParse) finish() Event {
	var cut bool
	if e.Message, cut = limit(e.Message, syslogMessage); cut {
		e.Truncated = true
	}
	e.Program, _ = limit(e.Program, 256)
	return e.Event
}

func (e *syslogParse) add(key, value string) {
	value, cut := limit(value, syslogAttribute)
	if value == "" || value == "-" {
		return
	}
	quoted, _ := json.Marshal(value)
	size := len(key) + len(quoted) + 8
	_, exists := e.Attributes[key]
	full := exists || len(e.Attributes) >= syslogPairs || e.used+size > syslogBudget
	if cut || full {
		e.Truncated = true
	}
	if full {
		return
	}
	if e.Attributes == nil {
		e.Attributes = map[string]string{}
	}
	e.Attributes[key] = value
	e.used += size
}

func (e *syslogParse) priority(s string) (string, bool) {
	end := strings.IndexByte(s, '>')
	if len(s) == 0 || s[0] != '<' || end < 2 || end > 4 {
		return s, false
	}
	for _, c := range s[1:end] {
		if c < '0' || c > '9' {
			return s, false
		}
	}
	value, _ := strconv.Atoi(s[1:end])
	if value > 191 {
		return s, false
	}
	facility, severity := value/8, value%8
	e.Facility, e.Severity = &facility, &severity
	return s[end+1:], true
}

func isTopics(s string) bool {
	if len(s) > 128 {
		return false
	}
	for topic := range strings.SplitSeq(s, ",") {
		if topic == "" {
			return false
		}
		for _, c := range topic {
			if (c < 'a' || c > 'z') && (c < '0' || c > '9') && c != '-' {
				return false
			}
		}
	}
	return true
}

// topics sets the most severe level a RouterOS topic list names.
func (e *syslogParse) topics(s string) {
	for topic := range strings.SplitSeq(s, ",") {
		if level, ok := topicSeverity[topic]; ok && (e.Severity == nil || level < *e.Severity) {
			e.Severity = &level
		}
	}
}

func (e *syslogParse) time(text string, at time.Time, known bool, received time.Time) {
	e.DeviceTimeText = text
	drift := math.Round(at.Sub(received).Seconds())
	// A clock further off than the column can hold is kept as text only.
	if !known || math.Abs(drift) > math.MaxInt32 {
		return
	}
	at, seconds := at.UTC(), int(drift)
	e.DeviceTime, e.Drift = &at, &seconds
}

func (e *syslogParse) stamp(token string, received time.Time, zone *time.Location) bool {
	if len(token) < 19 || len(token) > 64 {
		return false
	}
	for _, layout := range []string{time.RFC3339, "2006-01-02T15:04:05Z0700"} {
		if at, err := time.Parse(layout, token); err == nil {
			e.time(token, at, true, received)
			return true
		}
	}
	at, err := time.ParseInLocation("2006-01-02T15:04:05", token, cmp.Or(zone, time.UTC))
	if err == nil {
		e.time(token, at, zone != nil, received)
	}
	return err == nil
}

// header reads "time host" in BSD or ISO form and returns what follows. A BSD
// time has no year: take the year that puts it closest to the receipt time.
func (e *syslogParse) header(s string, received time.Time, zone *time.Location) string {
	var after string
	// Go also accepts shorter spellings such as "Nov 1 0:00:00". The fixed width is the format.
	if at, err := time.Parse("Jan _2 15:04:05", s[:min(len(s), 15)]); err == nil && len(s) >= 15 && (len(s) == 15 || s[15] == ' ') {
		var best time.Time
		for year := received.Year() - 1; zone != nil && year <= received.Year()+1; year++ {
			candidate := time.Date(year, at.Month(), at.Day(), at.Hour(), at.Minute(), at.Second(), 0, zone)
			if candidate.Day() == at.Day() && (best.IsZero() || candidate.Sub(received).Abs() < best.Sub(received).Abs()) {
				best = candidate
			}
		}
		e.time(s[:15], best, !best.IsZero(), received)
		after = strings.TrimPrefix(s[15:], " ")
	} else if token, rest, _ := strings.Cut(s, " "); e.stamp(token, received, zone) {
		after = rest
	} else {
		return s
	}
	host, rest, _ := strings.Cut(after, " ")
	host, _ = limit(host, 255)
	e.add("host", host)
	return rest
}

func (e *syslogParse) rfc5424(s string, received time.Time) bool {
	var field [5]string
	for i := range field {
		var found bool
		if field[i], s, found = strings.Cut(s, " "); !found || field[i] == "" {
			return false
		}
	}
	data := "-"
	if strings.HasPrefix(s, "[") {
		end, quoted := -1, false
		for i := 0; i < len(s) && end < 0; i++ {
			switch {
			case quoted && s[i] == '\\':
				i++
			case s[i] == '"':
				quoted = !quoted
			case !quoted && s[i] == ']' && (i+1 == len(s) || s[i+1] != '['):
				end = i + 1
			}
		}
		if end < 0 {
			return false
		}
		data, s = s[:end], s[end:]
	} else if s == "-" || strings.HasPrefix(s, "- ") {
		s = s[1:]
	} else {
		return false
	}
	if s != "" && s[0] != ' ' {
		return false
	}
	if field[0] != "-" && !e.stamp(field[0], received, nil) {
		return false
	}
	if field[2] != "-" {
		e.Program = field[2]
	}
	e.add("host", field[1])
	e.add("pid", field[3])
	e.add("msgid", field[4])
	e.add("sd", data)
	e.Message = strings.TrimPrefix(s, " ")
	return true
}

func (e *syslogParse) cef(s string, priority bool) bool {
	var field [6]string
	for i := range field {
		end := -1
		for j := 0; j < len(s) && end < 0; j++ {
			switch s[j] {
			case '\\':
				j++
			case '|':
				end = j
			}
		}
		if end < 0 {
			return false
		}
		field[i], s = cefHeader.Replace(s[:end]), s[end+1:]
	}
	for i, key := range []string{"cef_vendor", "cef_product", "cef_version", "cef_class"} {
		e.add(key, field[i])
	}
	e.Program = field[4]
	if !priority {
		if level, ok := cefSeverity[strings.ToLower(field[5])]; ok {
			e.Severity = &level
		} else if n, err := strconv.Atoi(field[5]); err == nil && n >= 0 && n <= 10 {
			level = [11]int{6, 6, 6, 6, 4, 4, 4, 3, 3, 2, 2}[n]
			e.Severity = &level
		} else if isTopics(field[4]) {
			e.topics(field[4])
		}
	}
	keys := cefKey.FindAllStringSubmatchIndex(s, -1)
	if len(keys) == 0 {
		e.Message = s
		return true
	}
	for i, at := range keys {
		end := len(s)
		if i+1 < len(keys) {
			end = keys[i+1][0]
		}
		key, value := s[at[2]:at[3]], cefValue.Replace(s[at[1]:end])
		if key == "msg" && e.Message == "" {
			e.Message = value
		} else if utf8.ValidString(key) {
			e.add(key, value)
		}
	}
	return true
}
