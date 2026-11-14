package core

import "unsafe"

// AlignedBuf は先頭アドレスが align バイト境界に揃ったバッファを返す。
// Windows の FILE_FLAG_NO_BUFFERING は、メモリ・オフセット・長さの全てがセクタ境界に揃っていることを要求する。
func AlignedBuf(size, align int) []byte {
	if align <= 0 {
		align = 4096
	}
	raw := make([]byte, size+align)
	off := int(uintptr(unsafe.Pointer(&raw[0])) & uintptr(align-1))
	if off != 0 {
		off = align - off
	}
	return raw[off : off+size : off+size]
}

func roundUp(n, m int64) int64 { return (n + m - 1) / m * m }

func isAligned(p []byte, a int) bool {
	return len(p) == 0 || int(uintptr(unsafe.Pointer(&p[0])))&(a-1) == 0
}
