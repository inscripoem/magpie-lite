//go:build unix

package sidecar

import (
	"os"
	"syscall"
)

// A replaced or misconfigured optional cache must not block on a pipe.
const indexReadFlags = os.O_RDONLY | syscall.O_NONBLOCK | syscall.O_NOFOLLOW
