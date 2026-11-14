//go:build !windows && !linux

package drives

import "errors"

// List はこのOSでは未対応(Windows と Linux のみ)。--device で明示的に指定するCLIは使えます。
func List(imagePath string) ([]Disk, error) {
	return nil, errors.New("このOSではドライブ一覧に対応していません")
}
