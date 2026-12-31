package synthetic

import (
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"slices"
	"strings"
	"time"

	"golang.org/x/net/dns/dnsmessage"
)

// A DNS check asks one server one question over UDP and reads the answer section. The
// reply comes from a server an operator named, so it is hostile input: at most maxDNSReply
// bytes are read, golang.org/x/net/dns/dnsmessage decodes them, and what is kept is plain
// text within a fixed size. The remote agent keeps answers by the same rules, so one check
// shows one list wherever it ran.

const (
	maxDNSReply    = 4096
	maxAnswers     = 16
	maxAnswerText  = 200  // one answer, its type included
	maxAnswerChars = 2000 // for all answers together, a quote counted twice
)

var dnsTypes = map[string]dnsmessage.Type{
	"A": dnsmessage.TypeA, "NS": dnsmessage.TypeNS, "CNAME": dnsmessage.TypeCNAME, "SOA": dnsmessage.TypeSOA,
	"PTR": dnsmessage.TypePTR, "MX": dnsmessage.TypeMX, "TXT": dnsmessage.TypeTXT, "AAAA": dnsmessage.TypeAAAA,
}

var rcodeNames = []string{"NOERROR", "FORMERR", "SERVFAIL", "NXDOMAIN", "NOTIMP", "REFUSED"}

var (
	errNotOurs   = errors.New("reply to another question")
	errMalformed = errors.New("malformed DNS message")
)

type dnsAnswer struct {
	rcode     int
	truncated bool
	answers   []string // the records of the type asked as text, sorted
}

// dnsQuestion is the one question a check asks: name, record type, class IN.
func dnsQuestion(name string, qtype dnsmessage.Type) (dnsmessage.Question, error) {
	name = strings.TrimSuffix(name, ".")
	if name == "" || len(name) > 253 {
		return dnsmessage.Question{}, errMalformed
	}
	for _, label := range strings.Split(name, ".") {
		if label == "" || len(label) > 63 {
			return dnsmessage.Question{}, errMalformed
		}
	}
	fqdn, err := dnsmessage.NewName(name + ".")
	if err != nil {
		return dnsmessage.Question{}, errMalformed
	}
	return dnsmessage.Question{Name: fqdn, Type: qtype, Class: dnsmessage.ClassINET}, nil
}

// dnsQuery builds the recursive query for question.
func dnsQuery(id uint16, question dnsmessage.Question) ([]byte, error) {
	msg := dnsmessage.Message{
		Header:    dnsmessage.Header{ID: id, RecursionDesired: true},
		Questions: []dnsmessage.Question{question},
	}
	return msg.Pack()
}

// dnsParse reads a reply to the question asked under id: its header and the answers of the
// type asked. A reply that carries another id or echoes another question is not ours.
func dnsParse(msg []byte, id uint16, asked dnsmessage.Question) (dnsAnswer, error) {
	var out dnsAnswer
	if len(msg) > maxDNSReply {
		return out, errMalformed
	}
	var parser dnsmessage.Parser
	header, err := parser.Start(msg)
	if err != nil {
		return out, errMalformed
	}
	if header.ID != id || !header.Response {
		return out, errNotOurs
	}
	out.truncated, out.rcode = header.Truncated, int(header.RCode)
	questions, err := parser.AllQuestions()
	if err != nil {
		return out, errMalformed
	}
	if len(questions) != 1 || questions[0].Type != asked.Type || questions[0].Class != asked.Class ||
		!strings.EqualFold(questions[0].Name.String(), asked.Name.String()) {
		return out, errNotOurs
	}
	budget := maxAnswerChars
	for len(out.answers) < maxAnswers {
		record, err := parser.AnswerHeader()
		if errors.Is(err, dnsmessage.ErrSectionDone) {
			break
		}
		var text string
		if err == nil {
			text, err = dnsRecord(&parser, record, asked.Type)
		}
		if err != nil {
			if out.truncated {
				break // a truncated reply may stop anywhere
			}
			return out, errMalformed
		}
		if text == "" {
			continue // a record of another type
		}
		// One answer is cut to size first, so the first always has room. After that a record
		// that does not fit is left out, and a shorter one after it may still fit.
		text = text[:min(len(text), maxAnswerText)]
		if cost := len(text) + strings.Count(text, `"`); cost <= budget {
			budget -= cost
			out.answers = append(out.answers, text)
		}
	}
	// A server may hand out the same records in another order each time.
	slices.Sort(out.answers)
	return out, nil
}

// name is a domain name as answers show it: no final dot, plain text.
func plain(name dnsmessage.Name) string {
	return printable(strings.TrimSuffix(name.String(), "."), 255)
}

// dnsRecord reads the record the parser stands at. It returns its text when it is of the
// type asked, and "" for any other record.
func dnsRecord(parser *dnsmessage.Parser, header dnsmessage.ResourceHeader, asked dnsmessage.Type) (string, error) {
	if header.Class != dnsmessage.ClassINET || header.Type != asked {
		return "", parser.SkipAnswer()
	}
	switch header.Type {
	case dnsmessage.TypeA:
		r, err := parser.AResource()
		return "A " + netip.AddrFrom4(r.A).String(), err
	case dnsmessage.TypeAAAA:
		r, err := parser.AAAAResource()
		return "AAAA " + netip.AddrFrom16(r.AAAA).String(), err
	case dnsmessage.TypeNS:
		r, err := parser.NSResource()
		return "NS " + plain(r.NS), err
	case dnsmessage.TypeCNAME:
		r, err := parser.CNAMEResource()
		return "CNAME " + plain(r.CNAME), err
	case dnsmessage.TypePTR:
		r, err := parser.PTRResource()
		return "PTR " + plain(r.PTR), err
	case dnsmessage.TypeMX:
		r, err := parser.MXResource()
		return fmt.Sprintf("MX %d %s", r.Pref, plain(r.MX)), err
	case dnsmessage.TypeSOA:
		r, err := parser.SOAResource()
		return fmt.Sprintf("SOA %s %s %d", plain(r.NS), plain(r.MBox), r.Serial), err
	case dnsmessage.TypeTXT:
		r, err := parser.TXTResource()
		parts := make([]string, len(r.TXT))
		for i, part := range r.TXT {
			parts[i] = `"` + printable(part, len(part)) + `"`
		}
		return "TXT " + strings.Join(parts, " "), err
	}
	return "", parser.SkipAnswer()
}

// reverseName is the name a PTR question for ip asks about.
func reverseName(ip netip.Addr) string {
	ip = ip.Unmap()
	if ip.Is4() {
		b := ip.As4()
		return fmt.Sprintf("%d.%d.%d.%d.in-addr.arpa", b[3], b[2], b[1], b[0])
	}
	b := ip.As16()
	var out strings.Builder
	for i := 15; i >= 0; i-- {
		fmt.Fprintf(&out, "%x.%x.", b[i]&0x0f, b[i]>>4)
	}
	return out.String() + "ip6.arpa"
}

// dns asks the named server for one record type and reports the response code and the
// answers. The server is an address and is passed through the guard like any target.
func (p *probe) dns() Result {
	opt := p.check.Options
	server, err := netip.ParseAddr(opt.Server)
	if err != nil {
		return failed(StateError, "A DNS check needs its server as an IP address.")
	}
	if err = p.guard.AllowedFor(server, p.check.TenantID, p.check.Tunnel); err != nil {
		return failed(StateError, err.Error())
	}
	record := opt.Record
	if record == "" {
		record = "A"
	}
	qtype, known := dnsTypes[record]
	if !known {
		return failed(StateError, "The server cannot ask for this record type.")
	}
	name := p.check.Target
	if ip, err := netip.ParseAddr(name); err == nil && record == "PTR" {
		name = reverseName(ip)
	}
	var idBytes [2]byte
	if _, err = rand.Read(idBytes[:]); err != nil {
		return failed(StateError, "The server could not prepare the question.")
	}
	id := binary.BigEndian.Uint16(idBytes[:])
	question, err := dnsQuestion(name, qtype)
	if err != nil {
		return failed(StateError, "This name cannot be asked about.")
	}
	query, err := dnsQuery(id, question)
	if err != nil {
		return failed(StateError, "This name cannot be asked about.")
	}
	server = server.Unmap()
	start := time.Now()
	conn, err := p.net.Dial(p.ctx, "udp", netip.AddrPortFrom(server, 53))
	if err != nil {
		return connectFailure(err)
	}
	defer func() { _ = conn.Close() }()
	if deadline, ok := p.ctx.Deadline(); ok {
		_ = conn.SetDeadline(deadline)
	}
	if _, err = conn.Write(query); err != nil {
		return connectFailure(err)
	}
	buf := make([]byte, maxDNSReply)
	var reply dnsAnswer
	for {
		n, err := conn.Read(buf)
		var timeout net.Error
		if errors.As(err, &timeout) && timeout.Timeout() {
			return failed(StateFail, "The DNS server timed out.")
		}
		if err != nil {
			return connectFailure(err)
		}
		if reply, err = dnsParse(buf[:n], id, question); err == nil {
			break
		}
		if !errors.Is(err, errNotOurs) {
			return failed(StateFail, "The DNS server sent a malformed answer.")
		}
	}
	rcode := fmt.Sprintf("RCODE%d", reply.rcode)
	if reply.rcode < len(rcodeNames) {
		rcode = rcodeNames[reply.rcode]
	}
	answers := reply.answers
	if answers == nil {
		answers = []string{}
	}
	r := Result{State: StateOK, LatencyMS: msPtr(time.Since(start)), Detail: map[string]any{
		"server": server.String(), "record": record, "rcode": rcode, "answers": answers,
	}}
	if reply.truncated {
		r.Detail["truncated"] = true
	}
	switch {
	case reply.rcode != 0:
		r.State, r.Detail["reason"] = StateFail, "The DNS server answered "+rcode+"."
	case len(reply.answers) == 0 && !reply.truncated:
		r.State, r.Detail["reason"] = StateFail, "The answer holds no "+record+" record."
	}
	return r
}
