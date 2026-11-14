#!/bin/sh
# Linux 上で Windows 用 exe をクロスコンパイルする(cgo不要)。使い方: ./build.sh  →  ../out/AI-Linux-USB-Writer.exe
set -e
cd "$(dirname "$0")"
mkdir -p ../out
[ -f cmd/usbwriter/rsrc_windows_amd64.syso ] || "$(go env GOPATH)/bin/rsrc" -manifest app.manifest -ico icon.ico -arch amd64 -o cmd/usbwriter/rsrc_windows_amd64.syso
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-H windowsgui -s -w" -o ../out/AI-Linux-USB-Writer.exe ./cmd/usbwriter
CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o ../out/usbwriter-linux ./cmd/usbwriter
ls -l ../out/AI-Linux-USB-Writer.exe ../out/usbwriter-linux
