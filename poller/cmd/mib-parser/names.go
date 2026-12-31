package main

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
)

// Name is one OID a bundled MIB names. Kind is "notification" or "object".
type Name struct{ OID, Name, Module, Kind string }

// Names lists every named OID in the MIB files of dir, sorted by OID. Where
// two modules name one OID, the first file name wins. Files that do not load
// are returned as skipped.
func Names(dir string) (names []Name, skipped []string, err error) {
	files, err := filepath.Glob(filepath.Join(dir, "*.txt"))
	if err != nil {
		return nil, nil, err
	}
	sort.Strings(files)
	seen := map[string]bool{}
	var walk func(module string, nodes []*OIDNode)
	walk = func(module string, nodes []*OIDNode) {
		for _, n := range nodes {
			if n.Name != "" && !seen[n.OID] {
				seen[n.OID] = true
				kind := "object"
				if n.Type == "notification" {
					kind = "notification"
				}
				names = append(names, Name{n.OID, n.Name, module, kind})
			}
			walk(module, n.Children)
		}
	}
	for _, file := range files {
		result, err := parseMIB(file, dir)
		if err != nil {
			skipped = append(skipped, filepath.Base(file))
			continue
		}
		walk(result.ModuleName, result.Nodes)
	}
	sort.Slice(names, func(i, j int) bool { return compareOID(names[i].OID, names[j].OID) })
	return names, skipped, nil
}

// writeNames writes one [oid, name, module, kind] row per line.
func writeNames(w io.Writer, names []Name) error {
	for i, n := range names {
		row, err := json.Marshal([4]string{n.OID, n.Name, n.Module, n.Kind})
		if err != nil {
			return err
		}
		lead := ","
		if i == 0 {
			lead = "["
		}
		if _, err := fmt.Fprintf(w, "%s%s\n", lead, row); err != nil {
			return err
		}
	}
	_, err := io.WriteString(w, "]\n")
	return err
}

func runNames(dir string) int {
	names, skipped, err := Names(dir)
	if err != nil || len(names) == 0 {
		fmt.Fprintf(os.Stderr, "tod-mib-parser: no names from %s: %v\n", dir, err)
		return 1
	}
	for _, file := range skipped {
		fmt.Fprintf(os.Stderr, "tod-mib-parser: skipped %s\n", file)
	}
	if err := writeNames(os.Stdout, names); err != nil {
		return 1
	}
	return 0
}
