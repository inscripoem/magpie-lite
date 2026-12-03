//go:build !unix

package sidecar

import "os"

const indexReadFlags = os.O_RDONLY
