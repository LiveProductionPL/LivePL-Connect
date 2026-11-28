package main

import (
	"bytes"
	"image/jpeg"
)

// captureJPEG gives one JPEG frame of the screen for the "video" channel. By default it is a
// screenshot encoded here. Linux under Wayland swaps it for frames from the desktop portal,
// which arrive already encoded (wayland_linux.go).
var captureJPEG = func() ([]byte, error) {
	img, err := CaptureScreen()
	if err != nil {
		return nil, err
	}
	var buf bytes.Buffer
	if err := jpeg.Encode(&buf, img, &jpeg.Options{Quality: jpegQuality}); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

// portalTokenFile keeps the permission to share the screen under Wayland (restore token of the
// RemoteDesktop portal), so that the next session can start without asking again. Linux only.
var portalTokenFile string
