//go:build windows

// Package winraw は Windows の物理ドライブを直接扱う: 列挙・ボリュームのロック/マウント解除・生書き込み。
// 実機のUSBメモリでしか動作確認できない部分なので、使うIOCTLと構造体の配置を定数・コメントで明示している。
package winraw

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"

	"ailinux/usbwriter/internal/drives"
)

// CTL_CODE(DeviceType, Function, Method, Access) = DeviceType<<16 | Access<<14 | Function<<2 | Method
const (
	ioctlStorageQueryProperty       = 0x002D1400 // IOCTL_STORAGE_QUERY_PROPERTY
	ioctlDiskGetLengthInfo          = 0x0007405C // IOCTL_DISK_GET_LENGTH_INFO
	ioctlDiskGetDriveGeometryEx     = 0x000700A0 // IOCTL_DISK_GET_DRIVE_GEOMETRY_EX
	ioctlVolumeGetVolumeDiskExtents = 0x00560000 // IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS
	ioctlDiskDeleteDriveLayout      = 0x0007C100 // IOCTL_DISK_DELETE_DRIVE_LAYOUT
	ioctlDiskUpdateProperties       = 0x00070140 // IOCTL_DISK_UPDATE_PROPERTIES
	fsctlLockVolume                 = 0x00090018
	fsctlUnlockVolume               = 0x0009001C
	fsctlDismountVolume             = 0x00090020
	fsctlAllowExtendedDasdIO        = 0x00090083

	fileFlagNoBuffering  = 0x20000000
	fileFlagWriteThrough = 0x80000000
	errorMoreData        = 234
)

// STORAGE_BUS_TYPE
const (
	busTypeScsi, busTypeAtapi, busTypeAta, busType1394, busTypeSsa, busTypeFibre = 1, 2, 3, 4, 5, 6
	busTypeUsb, busTypeRaid, busTypeIScsi, busTypeSas, busTypeSata, busTypeSd    = 7, 8, 9, 10, 11, 12
	busTypeMmc, busTypeVirtual, busTypeFileBackedVirtual, busTypeSpaces          = 13, 14, 15, 16
	busTypeNvme                                                                  = 17
)

func utf16(s string) *uint16 { p, _ := windows.UTF16PtrFromString(s); return p }

func openQuery(path string) (windows.Handle, error) {
	return windows.CreateFile(utf16(path), 0, windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE, nil, windows.OPEN_EXISTING, 0, 0)
}

func ioctl(h windows.Handle, code uint32, in []byte, out []byte) (uint32, error) {
	var ret uint32
	var ip, op *byte
	if len(in) > 0 {
		ip = &in[0]
	}
	if len(out) > 0 {
		op = &out[0]
	}
	err := windows.DeviceIoControl(h, code, ip, uint32(len(in)), op, uint32(len(out)), &ret, nil)
	return ret, err
}

func cstr(b []byte, off uint32) string {
	if off == 0 || int(off) >= len(b) {
		return ""
	}
	e := off
	for int(e) < len(b) && b[e] != 0 {
		e++
	}
	return strings.TrimSpace(string(b[off:e]))
}

func mapBus(b uint32) drives.Bus {
	switch b {
	case busTypeUsb:
		return drives.BusUSB
	case busTypeSd:
		return drives.BusSD
	case busTypeMmc:
		return drives.BusMMC
	case busTypeSata:
		return drives.BusSATA
	case busTypeAta, busTypeAtapi:
		return drives.BusATA
	case busTypeNvme:
		return drives.BusNVMe
	case busTypeScsi, busTypeIScsi:
		return drives.BusSCSI
	case busTypeSas:
		return drives.BusSAS
	case busTypeRaid:
		return drives.BusRAID
	case busTypeVirtual, busTypeFileBackedVirtual, busTypeSpaces:
		return drives.BusVirtual
	}
	return drives.BusOther
}

// volumeDisks は \\.\X: または \\?\Volume{...} が載っているディスク番号を返す。
func volumeDisks(h windows.Handle) ([]uint32, error) {
	// VOLUME_DISK_EXTENTS { DWORD NumberOfDiskExtents; DISK_EXTENT Extents[]; }、DISK_EXTENT は 24 バイト(先頭に DiskNumber)。Extents は offset 8 から。
	for size := 1024; size <= 1<<16; size *= 4 {
		buf := make([]byte, size)
		_, err := ioctl(h, ioctlVolumeGetVolumeDiskExtents, nil, buf)
		if err == windows.Errno(errorMoreData) {
			continue
		}
		if err != nil {
			return nil, err
		}
		n := binary.LittleEndian.Uint32(buf[0:4])
		var out []uint32
		for i := uint32(0); i < n && 8+24*(i+1) <= uint32(len(buf)); i++ {
			out = append(out, binary.LittleEndian.Uint32(buf[8+24*i:]))
		}
		return out, nil
	}
	return nil, errors.New("extents too large")
}

func driveLetterDisks() map[uint32][]string {
	res := map[uint32][]string{}
	for c := 'A'; c <= 'Z'; c++ {
		root := string(c) + ":\\"
		t := windows.GetDriveType(utf16(root))
		if t != windows.DRIVE_FIXED && t != windows.DRIVE_REMOVABLE {
			continue
		}
		h, err := openQuery(`\\.\` + string(c) + ":")
		if err != nil {
			continue
		}
		ds, err := volumeDisks(h)
		windows.CloseHandle(h)
		if err != nil {
			continue
		}
		for _, d := range ds {
			res[d] = append(res[d], string(c)+":")
		}
	}
	return res
}

func diskOfPath(p string, letters map[uint32][]string) map[uint32]bool {
	out := map[uint32]bool{}
	vol := strings.ToUpper(filepath.VolumeName(p))
	if len(vol) != 2 || vol[1] != ':' {
		return out
	}
	for n, ls := range letters {
		for _, l := range ls {
			if l == vol {
				out[n] = true
			}
		}
	}
	return out
}

func pagefileDisks(letters map[uint32][]string) map[uint32]bool {
	out := map[uint32]bool{}
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, `SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management`, registry.QUERY_VALUE)
	if err != nil {
		return out
	}
	defer k.Close()
	vals, _, err := k.GetStringsValue("PagingFiles")
	if err != nil {
		return out
	}
	for _, v := range vals {
		for n := range diskOfPath(strings.TrimSpace(v), letters) {
			out[n] = true
		}
	}
	return out
}

// List は物理ドライブを列挙する。imagePath は書き込むISO(そのISOが入っているディスクは除外するため)。
func List(imagePath string) ([]drives.Disk, error) {
	letters := driveLetterDisks()
	sysDir, _ := windows.GetSystemDirectory()
	system := diskOfPath(sysDir, letters)
	if sd := os.Getenv("SystemDrive"); sd != "" {
		for n := range diskOfPath(sd+`\`, letters) {
			system[n] = true
		}
	}
	page := pagefileDisks(letters)
	host := map[uint32]bool{}
	exe, _ := os.Executable()
	for _, p := range []string{exe, imagePath} {
		for n := range diskOfPath(p, letters) {
			host[n] = true
		}
	}
	var out []drives.Disk
	for i := 0; i < 64; i++ {
		path := fmt.Sprintf(`\\.\PhysicalDrive%d`, i)
		h, err := openQuery(path)
		if err != nil {
			continue
		}
		d := drives.Disk{ID: path, Number: i, SectorSize: 512, Bus: drives.BusUnknown}
		// STORAGE_PROPERTY_QUERY { PropertyId=StorageDeviceProperty(0); QueryType=PropertyStandardQuery(0); AdditionalParameters[1] }
		q := make([]byte, 12)
		buf := make([]byte, 2048)
		if _, err := ioctl(h, ioctlStorageQueryProperty, q, buf); err == nil {
			// STORAGE_DEVICE_DESCRIPTOR: +10 RemovableMedia(BOOLEAN) +12 VendorIdOffset +16 ProductIdOffset +24 SerialNumberOffset +28 BusType
			d.Removable = buf[10] != 0
			d.Vendor = cstr(buf, binary.LittleEndian.Uint32(buf[12:]))
			d.Model = cstr(buf, binary.LittleEndian.Uint32(buf[16:]))
			d.Serial = cstr(buf, binary.LittleEndian.Uint32(buf[24:]))
			d.Bus = mapBus(binary.LittleEndian.Uint32(buf[28:]))
		}
		lb := make([]byte, 8)
		if _, err := ioctl(h, ioctlDiskGetLengthInfo, nil, lb); err == nil {
			d.SizeBytes = int64(binary.LittleEndian.Uint64(lb))
		}
		gb := make([]byte, 128)
		if _, err := ioctl(h, ioctlDiskGetDriveGeometryEx, nil, gb); err == nil {
			// DISK_GEOMETRY_EX: DISK_GEOMETRY(24バイト: +20 BytesPerSector) の後ろに DiskSize
			if bps := binary.LittleEndian.Uint32(gb[20:]); bps >= 512 && bps <= 65536 {
				d.SectorSize = int(bps)
			}
		}
		windows.CloseHandle(h)
		d.Letters = letters[uint32(i)]
		sort.Strings(d.Letters)
		n := uint32(i)
		d.IsSystem, d.IsBoot, d.HasPage, d.HostsApp = system[n], system[n], page[n], host[n]
		out = append(out, d)
	}
	return out, nil
}

// ---- 書き込みセッション ------------------------------------------------------------

type Session struct {
	Dev     *PhysDevice
	locked  []windows.Handle
	Warning string // レイアウト削除に失敗した等、続行はできたが伝えたいこと
}

type PhysDevice struct {
	mu     sync.Mutex
	h      windows.Handle
	size   int64
	sector int
}

func (p *PhysDevice) Size() int64     { return p.size }
func (p *PhysDevice) SectorSize() int { return p.sector }

func (p *PhysDevice) WriteAt(b []byte, off int64) (int, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	var n uint32
	ov := windows.Overlapped{Offset: uint32(off), OffsetHigh: uint32(off >> 32)} // 同期ハンドルでは、これが読み書き位置になる
	if err := windows.WriteFile(p.h, b, &n, &ov); err != nil {
		return int(n), err
	}
	return int(n), nil
}

func (p *PhysDevice) ReadAt(b []byte, off int64) (int, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	var n uint32
	ov := windows.Overlapped{Offset: uint32(off), OffsetHigh: uint32(off >> 32)}
	if err := windows.ReadFile(p.h, b, &n, &ov); err != nil {
		return int(n), err
	}
	if int(n) < len(b) {
		return int(n), io.EOF
	}
	return int(n), nil
}

func (p *PhysDevice) Sync() error  { return windows.FlushFileBuffers(p.h) }
func (p *PhysDevice) Close() error { return nil } // 本体の解放は Session.Close で行う

var ErrBusy = errors.New("USBメモリを他のプログラムが使用中です。エクスプローラーやウイルス対策ソフトのスキャンが終わるまで待つか、USBメモリを開いているウィンドウを閉じてもう一度試してください")

// lockVolumesOf は target ディスク上の全ボリュームをロックしてマウント解除する(ロックは Session.Close まで保持)。
func lockVolumesOf(target uint32) ([]windows.Handle, error) {
	var locked []windows.Handle
	fail := func(err error) ([]windows.Handle, error) {
		for _, h := range locked {
			windows.CloseHandle(h)
		}
		return nil, err
	}
	name := make([]uint16, 260)
	fh, err := windows.FindFirstVolume(&name[0], uint32(len(name)))
	if err != nil {
		return nil, nil // ボリュームが一つもない(未初期化のUSBメモリ)
	}
	defer windows.FindVolumeClose(fh)
	for {
		vol := strings.TrimRight(windows.UTF16ToString(name), `\`)
		h, err := windows.CreateFile(utf16(vol), windows.GENERIC_READ|windows.GENERIC_WRITE,
			windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE, nil, windows.OPEN_EXISTING, 0, 0)
		if err == nil {
			ds, derr := volumeDisks(h)
			mine := false
			if derr == nil {
				for _, d := range ds {
					if d == target {
						mine = true
					}
				}
			}
			if !mine {
				windows.CloseHandle(h)
			} else {
				ok := false
				for try := 0; try < 20; try++ { // 最大約10秒
					if _, err := ioctl(h, fsctlLockVolume, nil, nil); err == nil {
						ok = true
						break
					}
					time.Sleep(500 * time.Millisecond)
				}
				if !ok {
					windows.CloseHandle(h)
					return fail(ErrBusy)
				}
				if _, err := ioctl(h, fsctlDismountVolume, nil, nil); err != nil {
					windows.CloseHandle(h)
					return fail(fmt.Errorf("USBメモリのマウント解除に失敗しました: %w", err))
				}
				locked = append(locked, h)
			}
		}
		if err := windows.FindNextVolume(fh, &name[0], uint32(len(name))); err != nil {
			break
		}
	}
	return locked, nil
}

// OpenForWrite は選んだディスクを書き込み用に開く: ボリュームのロック→マウント解除→物理ドライブを
// NO_BUFFERING|WRITE_THROUGH で開く→パーティション表の削除。
func OpenForWrite(d drives.Disk) (*Session, error) {
	locked, err := lockVolumesOf(uint32(d.Number))
	if err != nil {
		return nil, err
	}
	h, err := windows.CreateFile(utf16(d.ID), windows.GENERIC_READ|windows.GENERIC_WRITE,
		windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE, nil, windows.OPEN_EXISTING,
		windows.FILE_ATTRIBUTE_NORMAL|fileFlagNoBuffering|fileFlagWriteThrough, 0)
	if err != nil {
		for _, l := range locked {
			windows.CloseHandle(l)
		}
		if errors.Is(err, windows.ERROR_ACCESS_DENIED) {
			return nil, errors.New("USBメモリを開けません(アクセス拒否)。管理者として実行されているか、ウイルス対策ソフトの保護機能が書き込みを止めていないか確認してください")
		}
		return nil, fmt.Errorf("USBメモリを開けません: %w", err)
	}
	s := &Session{locked: locked}
	// ディスク末尾まで読み書きできるようにする(失敗しても続行)
	ioctl(h, fsctlAllowExtendedDasdIO, nil, nil)
	// サイズを再確認(列挙時から変わっていないこと)
	lb := make([]byte, 8)
	if _, err := ioctl(h, ioctlDiskGetLengthInfo, nil, lb); err != nil {
		windows.CloseHandle(h)
		s.Close()
		return nil, fmt.Errorf("USBメモリの容量を確認できません: %w", err)
	}
	size := int64(binary.LittleEndian.Uint64(lb))
	if size != d.SizeBytes {
		windows.CloseHandle(h)
		s.Close()
		return nil, errors.New("USBメモリの容量が一覧表示のときと変わっています。抜き差ししてもう一度選び直してください")
	}
	// パーティション表を消す(diskpart 不要)。失敗しても先頭から上書きするので続行する
	if _, err := ioctl(h, ioctlDiskDeleteDriveLayout, nil, nil); err != nil {
		s.Warning = "パーティション表の削除に失敗しましたが、先頭から上書きして続行します"
	}
	s.Dev = &PhysDevice{h: h, size: size, sector: d.SectorSize}
	return s, nil
}

// Close は書き込み後の後始末: Windowsにパーティション表を読み直させ、ロックを解除してハンドルを閉じる。
func (s *Session) Close() {
	if s.Dev != nil {
		ioctl(s.Dev.h, ioctlDiskUpdateProperties, nil, nil)
		windows.CloseHandle(s.Dev.h)
		s.Dev = nil
	}
	for _, h := range s.locked {
		ioctl(h, fsctlUnlockVolume, nil, nil)
		windows.CloseHandle(h)
	}
	s.locked = nil
}
