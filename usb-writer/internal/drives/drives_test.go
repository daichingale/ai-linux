package drives

import (
	"strings"
	"testing"
)

const GiB = int64(1) << 30

func usb(n int, size int64) Disk {
	return Disk{ID: "d", Number: n, Vendor: "SanDisk", Model: "Ultra", SizeBytes: size, SectorSize: 512, Bus: BusUSB, Removable: true, Letters: []string{"E:"}}
}

func TestCheckAllowsPlainUSB(t *testing.T) {
	if v := Check(usb(3, 32*GiB), 3*GiB, false); !v.OK {
		t.Fatal(v.Reason)
	}
}

func TestCheckRejections(t *testing.T) {
	mod := func(f func(*Disk)) Disk { d := usb(3, 32*GiB); f(&d); return d }
	cases := []struct {
		name string
		d    Disk
		adv  bool
		want string
	}{
		{"system", mod(func(d *Disk) { d.IsSystem = true }), true, "Windows"},
		{"boot", mod(func(d *Disk) { d.IsBoot = true }), true, "起動"},
		{"pagefile", mod(func(d *Disk) { d.HasPage = true }), true, "ページファイル"},
		{"hosts exe/iso", mod(func(d *Disk) { d.HostsApp = true }), true, "ISO"},
		{"internal sata even if flagged removable", mod(func(d *Disk) { d.Bus = BusSATA }), true, "内蔵"},
		{"nvme", mod(func(d *Disk) { d.Bus = BusNVMe; d.Removable = false }), true, "内蔵"},
		{"scsi/raid", mod(func(d *Disk) { d.Bus = BusRAID }), true, "内蔵"},
		{"virtual", mod(func(d *Disk) { d.Bus = BusVirtual }), true, "内蔵"},
		{"unknown bus", mod(func(d *Disk) { d.Bus = BusUnknown }), true, "内蔵"},
		{"SD not removable", mod(func(d *Disk) { d.Bus = BusSD; d.Removable = false }), true, "取り外し"},
		{"mounted", mod(func(d *Disk) { d.Mounted = true }), true, "使用中"},
		{"no media", mod(func(d *Disk) { d.SizeBytes = 0 }), true, "メディア"},
		{"too small", usb(3, 2*GiB), true, "容量が足りません"},
		{"huge w/o advanced", usb(3, 2000*GiB), false, "256GB"},
	}
	for _, c := range cases {
		v := Check(c.d, 3*GiB, c.adv)
		if v.OK || !strings.Contains(v.Reason, c.want) {
			t.Errorf("%s: ok=%v reason=%q (want contains %q)", c.name, v.OK, v.Reason, c.want)
		}
	}
}

func TestCheckSizeBoundaryAndAdvanced(t *testing.T) {
	if v := Check(usb(1, 256*GiB), 0, false); !v.OK {
		t.Fatalf("exactly 256GiB should pass: %s", v.Reason)
	}
	if v := Check(usb(1, 256*GiB+1), 0, false); v.OK {
		t.Fatal("256GiB+1 should be refused")
	}
	if v := Check(usb(1, 2000*GiB), 0, true); !v.OK {
		t.Fatal("advanced toggle should allow big USB disk")
	}
	// advanced でも USB 以外/システムは許可しない
	d := usb(1, 2000*GiB)
	d.Bus = BusSATA
	if Check(d, 0, true).OK {
		t.Fatal("advanced must not allow internal disks")
	}
}

func TestSDRemovableAllowed(t *testing.T) {
	d := usb(2, 16*GiB)
	d.Bus = BusSD
	if !Check(d, 3*GiB, false).OK {
		t.Fatal("removable SD should be allowed")
	}
}

func TestEligibleOrderAndReasons(t *testing.T) {
	sys := Disk{Number: 0, Bus: BusNVMe, SizeBytes: 512 * GiB, IsSystem: true, Model: "Samsung"}
	all := []Disk{usb(5, 16*GiB), sys, usb(2, 64*GiB), {Number: 1, Bus: BusSATA, SizeBytes: GiB * 1000, Model: "HDD"}}
	ok, rej := Eligible(all, 3*GiB, false)
	if len(ok) != 2 || ok[0].Number != 2 || ok[1].Number != 5 {
		t.Fatalf("ok = %+v", ok)
	}
	if len(rej) != 2 || rej[0].Reason == "" || rej[1].Reason == "" {
		t.Fatalf("rej = %+v", rej)
	}
}

func TestSameDiskDetectsSwap(t *testing.T) {
	a := usb(3, 32*GiB)
	b := a
	if !SameDisk(a, b) {
		t.Fatal("identical disks differ")
	}
	b.SizeBytes = 16 * GiB
	if SameDisk(a, b) {
		t.Fatal("size change not detected")
	}
	b = a
	b.Serial = "XYZ"
	if SameDisk(a, b) {
		t.Fatal("serial change not detected")
	}
	b = a
	b.Number = 4
	if SameDisk(a, b) {
		t.Fatal("number change not detected")
	}
}

func TestLabelShowsLetterModelSizeNumber(t *testing.T) {
	l := usb(3, 32*GiB).Label()
	for _, s := range []string{"E:", "SanDisk Ultra", "32.0 GB", "ディスク 3"} {
		if !strings.Contains(l, s) {
			t.Errorf("label %q lacks %q", l, s)
		}
	}
}
