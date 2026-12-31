package ifmib

import (
	"github.com/gosnmp/gosnmp"
	"github.com/stretchr/testify/require"
	"testing"
)

func TestSparse(t *testing.T) {
	rows := map[int]row{
		8:  {"name": {Value: []byte("port1")}, "in64": {Value: uint64(3)}},
		12: {"descr": {Value: []byte("vlan10")}, "in32": {Type: gosnmp.Counter32, Value: uint(43)}, "out32": {Type: gosnmp.Counter32, Value: uint(0)}},
		14: {"name": {Value: []byte("port1")}, "out64": {Value: uint64(1)}},
	}
	r := resolve(rows)
	require.Len(t, r, 3)
	require.False(t, r[0].Unique)
	require.Equal(t, 0, r[0].Bits)
	require.Equal(t, 32, r[1].Bits)
	require.Equal(t, "vlan10", r[1].Name)
	require.True(t, r[1].Unique)
}
