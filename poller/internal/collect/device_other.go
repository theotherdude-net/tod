//go:build !linux

package collect

import (
	"errors"
	"syscall"
)

func bindDevice(string) func(string, string, syscall.RawConn) error {
	return func(string, string, syscall.RawConn) error { return errors.New("verified ingress requires Linux") }
}
