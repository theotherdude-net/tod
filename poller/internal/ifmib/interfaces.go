// Package ifmib reads interface identity and byte counters without vendor assumptions.
package ifmib

import (
	"context"
	"errors"
	"sort"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/gosnmp/gosnmp"
)

const basic = "1.3.6.1.2.1.2.2.1."
const extended = "1.3.6.1.2.1.31.1.1.1."

type Interface struct {
	Index  int    `json:"index"`
	Name   string `json:"name"`
	Alias  string `json:"alias,omitempty"`
	Type   int    `json:"if_type"`
	Status int    `json:"status"`
	Bits   int    `json:"bits"`
	Unique bool   `json:"unique"`
	Rx     uint64 `json:"-"`
	Tx     uint64 `json:"-"`
}

type row map[string]gosnmp.SnmpPDU

func label(p gosnmp.SnmpPDU) string {
	v, _ := p.Value.([]byte)
	if !utf8.Valid(v) || strings.IndexFunc(string(v), unicode.IsControl) >= 0 {
		return ""
	}
	return strings.TrimSpace(string(v))
}

func counters(r row) (uint64, uint64, int) {
	rx, a := r["in64"].Value.(uint64)
	tx, b := r["out64"].Value.(uint64)
	if a && b {
		return rx, tx, 64
	}
	x, a := r["in32"].Value.(uint)
	y, b := r["out32"].Value.(uint)
	if a && b && r["in32"].Type == gosnmp.Counter32 && r["out32"].Type == gosnmp.Counter32 {
		return uint64(x), uint64(y), 32
	}
	return 0, 0, 0
}

func resolve(rows map[int]row) []Interface {
	out := make([]Interface, 0, len(rows))
	counts := map[string]int{}
	for idx, r := range rows {
		name := label(r["name"])
		if name == "" {
			name = label(r["descr"])
		}
		if name == "" {
			continue
		}
		typ, _ := r["type"].Value.(int)
		status, _ := r["status"].Value.(int)
		rx, tx, bits := counters(r)
		alias := label(r["alias"])
		if len(alias) > 128 {
			alias = ""
		}
		counts[name]++
		out = append(out, Interface{idx, name, alias, typ, status, bits, false, rx, tx})
	}
	for i, v := range out {
		out[i].Unique = counts[v.Name] == 1 && len(v.Name) <= 64 && v.Name != "UniFi uplink"
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Index < out[j].Index })
	return out
}

// Read walks columns independently and joins sparse rows by ifIndex.
func Read(ctx context.Context, g *gosnmp.GoSNMP, preview bool) ([]Interface, error) {
	rows := map[int]row{}
	old := g.Context
	g.Context = ctx
	defer func() { g.Context = old }()
	walk := func(key, oid string) error {
		count := 0
		handler := func(p gosnmp.SnmpPDU) error {
			count++
			if count > 1024 {
				return errors.New("interface table exceeds 1024 rows")
			}
			if err := ctx.Err(); err != nil {
				return err
			}
			suffix, ok := strings.CutPrefix(strings.TrimPrefix(p.Name, "."), oid+".")
			idx, err := strconv.Atoi(suffix)
			if !ok || err != nil || idx < 1 {
				return nil
			}
			if rows[idx] == nil {
				if len(rows) >= 1024 {
					return errors.New("too many interface indexes")
				}
				rows[idx] = row{}
			}
			rows[idx][key] = p
			return nil
		}
		if g.Version == gosnmp.Version1 {
			return g.Walk(oid, handler)
		}
		return g.BulkWalk(oid, handler)
	}
	cols := [][2]string{{"name", extended + "1"}, {"descr", basic + "2"}, {"in64", extended + "6"}, {"out64", extended + "10"}}
	if preview {
		cols = append(cols, [2]string{"alias", extended + "18"}, [2]string{"type", basic + "3"}, [2]string{"status", basic + "8"})
	}
	for _, c := range cols {
		if err := walk(c[0], c[1]); err != nil {
			return nil, err
		}
	}
	for _, r := range rows {
		if _, _, bits := counters(r); bits == 0 {
			if err := walk("in32", basic+"10"); err != nil {
				return nil, err
			}
			if err := walk("out32", basic+"16"); err != nil {
				return nil, err
			}
			break
		}
	}
	return resolve(rows), nil
}
