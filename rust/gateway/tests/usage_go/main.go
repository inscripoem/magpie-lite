// usage_go is an offline bridge to the actual Go usage.Append/Load functions.
// Build only with the source guard in ../usage_bridge.py; no gateway or vendor
// process is started, and every test has its own HOME/XDG_CONFIG_HOME.
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"time"

	"github.com/yetone/magpie/internal/usage"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: usage-go write|read")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "write":
		var rows []usage.Record
		if err := json.NewDecoder(os.Stdin).Decode(&rows); err != nil {
			panic(err)
		}
		for _, row := range rows {
			usage.Append(row)
		}
	case "read":
	default:
		panic("unknown usage bridge action")
	}
	rows := usage.Load(time.Time{})
	if rows == nil {
		rows = []usage.Record{}
	}
	if err := json.NewEncoder(os.Stdout).Encode(rows); err != nil {
		panic(err)
	}
}
