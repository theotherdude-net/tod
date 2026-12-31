package collect

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/gosnmp/gosnmp"
)

const (
	trapValue  = 256  // bytes of one value that are kept
	trapBudget = 5500 // bytes of varbind JSON, under the 8,192 the table allows
	sysUpTime  = ".1.3.6.1.2.1.1.3.0"
	trapOID    = ".1.3.6.1.6.3.1.1.4.1.0"
	standard   = "1.3.6.1.6.3.1.1.5."
)

// ErrInform marks an InformRequest. Informs need a reply, which 10.0 does not send.
var ErrInform = errors.New("SNMP inform is not supported")

var errTrap = errors.New("not a readable SNMP v1 or v2c trap")

var knownTraps = map[string]struct {
	name     string
	severity int
}{
	standard + "1": {"cold start", 4},
	standard + "2": {"warm start", 5},
	standard + "3": {"link down", 3},
	standard + "4": {"link up", 5},
	standard + "5": {"authentication failure", 4},
}

var linkFields = [3][2]string{
	{"if_index", "1.3.6.1.2.1.2.2.1.1."},
	{"if_name", "1.3.6.1.2.1.31.1.1.1.1."},
	{"if_oper_status", "1.3.6.1.2.1.2.2.1.8."},
}

// Varbind is one variable as sent: its OID, a type word and the value as text.
type Varbind struct{ OID, Type, Value string }

func (v Varbind) MarshalJSON() ([]byte, error) {
	return json.Marshal([3]string{v.OID, v.Type, v.Value})
}

// Trap is a decoded notification. The community is never part of it.
type Trap struct {
	Version   string
	OID       string
	Uptime    *uint32
	Varbinds  []Varbind
	Count     int // variables sent, which can exceed those kept
	Truncated bool
}

// DecodeTrap reads one SNMP v1 or v2c trap datagram. The caller has already
// tied the sender to a device by its path. The community is read past and
// discarded, and proves nothing.
func DecodeTrap(b []byte) (trap Trap, err error) {
	// The BER decoder is a dependency reading untrusted bytes.
	defer func() {
		if recover() != nil {
			trap, err = Trap{}, errTrap
		}
	}()
	packet, err := (&gosnmp.GoSNMP{}).UnmarshalTrap(b, false)
	if err != nil || packet == nil {
		return Trap{}, errTrap
	}
	variables := packet.Variables
	switch {
	case packet.Version == gosnmp.Version1 && packet.PDUType == gosnmp.Trap:
		trap.Version = "1"
		uptime := uint32(packet.Timestamp)
		trap.Uptime = &uptime
		// RFC 3584 section 3.1.
		enterprise := strings.TrimPrefix(packet.Enterprise, ".")
		switch {
		case packet.GenericTrap >= 0 && packet.GenericTrap <= 5:
			trap.OID = standard + strconv.Itoa(packet.GenericTrap+1)
		case packet.GenericTrap == 6 && packet.SpecificTrap >= 0 && isOID(enterprise):
			trap.OID = enterprise + ".0." + strconv.Itoa(packet.SpecificTrap)
		default:
			return Trap{}, errTrap
		}
	case packet.Version == gosnmp.Version2c && packet.PDUType == gosnmp.SNMPv2Trap:
		trap.Version = "2c"
		if len(variables) < 2 || variables[0].Name != sysUpTime || variables[1].Name != trapOID {
			return Trap{}, errTrap
		}
		uptime, isTicks := variables[0].Value.(uint32)
		oid, _ := variables[1].Value.(string)
		if trap.OID = strings.TrimPrefix(oid, "."); !isTicks || variables[1].Type != gosnmp.ObjectIdentifier || !isOID(trap.OID) {
			return Trap{}, errTrap
		}
		trap.Uptime, variables = &uptime, variables[2:]
	case packet.Version == gosnmp.Version2c && packet.PDUType == gosnmp.InformRequest:
		return Trap{}, ErrInform
	default:
		return Trap{}, errTrap
	}
	trap.Count, trap.Varbinds = len(variables), []Varbind{}
	used := 0
	for _, variable := range variables {
		v := Varbind{OID: strings.TrimPrefix(variable.Name, ".")}
		var cut bool
		v.Type, v.Value, cut = trapText(variable)
		quoted, _ := json.Marshal(v.Value)
		if used += len(v.OID) + len(v.Type) + len(quoted) + 12; used > trapBudget || !isOID(v.OID) {
			trap.Truncated = true
			break
		}
		trap.Truncated = trap.Truncated || cut
		trap.Varbinds = append(trap.Varbinds, v)
	}
	return trap, nil
}

func isOID(s string) bool {
	if s == "" || len(s) > 512 || s[0] == '.' || s[len(s)-1] == '.' || strings.Contains(s, "..") {
		return false
	}
	for _, c := range s {
		if (c < '0' || c > '9') && c != '.' {
			return false
		}
	}
	return true
}

func trapText(v gosnmp.SnmpPDU) (kind, value string, cut bool) {
	octets := func(kind string) (string, string, bool) {
		data, _ := v.Value.([]byte)
		if cut = len(data) > trapValue; cut {
			data = data[:trapValue]
		}
		// Text is kept only when it has nothing a terminal would act on.
		if kind == "string" && utf8.Valid(data) && clean(data) == string(data) {
			return kind, string(data), cut
		}
		return "hex", hex.EncodeToString(data), cut
	}
	number := func(kind string) (string, string, bool) {
		return kind, gosnmp.ToBigInt(v.Value).String(), false
	}
	switch v.Type {
	case gosnmp.Integer:
		return number("integer")
	case gosnmp.Counter32:
		return number("counter32")
	case gosnmp.Gauge32:
		return number("gauge32")
	case gosnmp.TimeTicks:
		return number("timeticks")
	case gosnmp.Counter64:
		return number("counter64")
	case gosnmp.Uinteger32:
		return number("unsigned32")
	case gosnmp.OctetString:
		return octets("string")
	case gosnmp.Opaque, gosnmp.BitString:
		return octets("hex")
	case gosnmp.ObjectIdentifier, gosnmp.IPAddress:
		text, _ := v.Value.(string)
		if text = strings.TrimPrefix(text, "."); !isOID(text) {
			return "other", "", false
		}
		if v.Type == gosnmp.IPAddress {
			return "ip", text, false
		}
		return "oid", text, false
	case gosnmp.Null:
		return "null", "", false
	}
	return "other", "", false
}

// Body is the stored event. Known standard traps get a name and severity.
// Other traps keep their OIDs and are named later from loaded MIB names.
func (t Trap) Body() json.RawMessage {
	attributes := map[string]any{"version": t.Version, "trap_oid": t.OID, "varbind_count": t.Count, "varbinds": t.Varbinds}
	if t.Uptime != nil {
		attributes["uptime"] = *t.Uptime
	}
	event := struct {
		Severity   *int           `json:"severity,omitempty"`
		Message    string         `json:"message"`
		Truncated  bool           `json:"truncated,omitempty"`
		Attributes map[string]any `json:"attributes"`
	}{Message: "Unknown trap", Truncated: t.Truncated, Attributes: attributes}
	if known, ok := knownTraps[t.OID]; ok {
		event.Message, event.Severity = known.name, &known.severity
	}
	if t.OID == standard+"3" || t.OID == standard+"4" {
		for _, v := range t.Varbinds {
			for _, field := range linkFields {
				if strings.HasPrefix(v.OID, field[1]) {
					attributes[field[0]] = v.Value
				}
			}
		}
	}
	body, _ := json.Marshal(event)
	return body
}
