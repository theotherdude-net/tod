package collect

import "syscall"

// Bind before the socket can receive anything. An address bind alone allows
// packets for that IP arriving on the other interface on Linux.
func bindDevice(device string) func(string, string, syscall.RawConn) error {
	return func(_, _ string, conn syscall.RawConn) error {
		var bindErr error
		if err := conn.Control(func(fd uintptr) { bindErr = syscall.BindToDevice(int(fd), device) }); err != nil {
			return err
		}
		return bindErr
	}
}
