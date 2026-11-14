//go:build linux

package drives

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

func readTrim(p string) string {
	b, _ := os.ReadFile(p)
	return strings.TrimSpace(string(b))
}

// List は /sys/block から物理ディスクを列挙する。USBバス/リムーバブルの判断材料と、
// ルート(/)・/boot・マウント中かを集める。判定そのものは Check がする。
func List(imagePath string) ([]Disk, error) {
	mounts := map[string][]string{} // /dev/sdb1 -> [マウント先]
	if b, err := os.ReadFile("/proc/mounts"); err == nil {
		for _, l := range strings.Split(string(b), "\n") {
			f := strings.Fields(l)
			if len(f) >= 2 && strings.HasPrefix(f[0], "/dev/") {
				real, err := filepath.EvalSymlinks(f[0])
				if err != nil {
					real = f[0]
				}
				mounts[real] = append(mounts[real], f[1])
			}
		}
	}
	ents, err := os.ReadDir("/sys/block")
	if err != nil {
		return nil, err
	}
	var out []Disk
	for i, e := range ents {
		n := e.Name()
		if strings.HasPrefix(n, "loop") || strings.HasPrefix(n, "ram") || strings.HasPrefix(n, "zram") || strings.HasPrefix(n, "dm-") || strings.HasPrefix(n, "sr") {
			continue
		}
		sys := "/sys/block/" + n
		sectors, _ := strconv.ParseInt(readTrim(sys+"/size"), 10, 64)
		d := Disk{ID: "/dev/" + n, Number: i, SizeBytes: sectors * 512, SectorSize: 512,
			Vendor: readTrim(sys + "/device/vendor"), Model: readTrim(sys + "/device/model"),
			Removable: readTrim(sys+"/removable") == "1", Bus: BusOther}
		if real, err := filepath.EvalSymlinks(sys); err == nil {
			switch {
			case strings.Contains(real, "/usb"):
				d.Bus = BusUSB
			case strings.HasPrefix(n, "nvme"):
				d.Bus = BusNVMe
			case strings.HasPrefix(n, "mmcblk"):
				d.Bus = BusMMC
			case strings.Contains(real, "/ata"):
				d.Bus = BusSATA
			case strings.Contains(real, "/virtio"):
				d.Bus = BusVirtual
			}
		}
		if ls, err := strconv.Atoi(readTrim(sys + "/queue/logical_block_size")); err == nil && ls > 0 {
			d.SectorSize = ls
		}
		for dev, at := range mounts {
			base := filepath.Base(dev)
			if base == n || strings.HasPrefix(base, n) && len(base) > len(n) {
				d.Mounted = true
				for _, m := range at {
					if m == "/" || m == "/usr" || m == "/home" || m == "/var" {
						d.IsSystem = true
					}
					if strings.HasPrefix(m, "/boot") {
						d.IsBoot = true
					}
					if imagePath != "" && strings.HasPrefix(imagePath, m) && m != "/" {
						d.HostsApp = true
					}
				}
			}
		}
		out = append(out, d)
	}
	return out, nil
}
