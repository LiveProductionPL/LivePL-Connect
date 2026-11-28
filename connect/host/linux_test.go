//go:build linux

package main

import (
	"bufio"
	"bytes"
	"fmt"
	"testing"

	"github.com/godbus/dbus/v5"
)

func TestEvdevKey(t *testing.T) {
	cases := map[int]int{
		'A': 30, 'Q': 16, 'Z': 44, 'M': 50, // letters by position
		'1': 2, '9': 10, '0': 11, // digits
		0x70: 59, 0x79: 68, 0x7A: 87, 0x7B: 88, // F1, F10, F11, F12
		0x0D: 28, 0x1B: 1, 0x20: 57, 0x08: 14, // Enter, Esc, Space, Backspace
		0x25: 105, 0x28: 108, 0x2E: 111, // Left, Down, Delete
		0xA5: 100, 0x5B: 125, // AltGr, Super
		0xFF: 0, // unknown
	}
	for vk, want := range cases {
		if got := evdevKey(vk); got != want {
			t.Errorf("evdevKey(%#x) = %d, want %d", vk, got, want)
		}
	}
}

func TestWheelAndButtons(t *testing.T) {
	if wheelSteps(120) != -1 || wheelSteps(-240) != 2 || wheelSteps(30) != -1 || wheelSteps(0) != 0 {
		t.Errorf("wheelSteps: %d %d %d %d", wheelSteps(120), wheelSteps(-240), wheelSteps(30), wheelSteps(0))
	}
	if buttonEvdev(0) != 0x110 || buttonEvdev(1) != 0x111 || buttonEvdev(2) != 0x112 {
		t.Errorf("buttonEvdev")
	}
}

func TestRuneKeysym(t *testing.T) {
	cases := map[rune]uint32{'a': 'a', 'Z': 'Z', ' ': 0x20, 'ó': 0xf3, 'ą': 0x01000105, 'ż': 0x0100017c, '€': 0x010020ac, '\n': 0xff0d}
	for r, want := range cases {
		if got := runeKeysym(r); got != want {
			t.Errorf("runeKeysym(%q) = %#x, want %#x", r, got, want)
		}
	}
}

// multipartmux output as GStreamer writes it, two frames
func TestReadMultipart(t *testing.T) {
	var in bytes.Buffer
	for _, f := range [][]byte{[]byte("\xff\xd8pierwsza\xff\xd9"), []byte("\xff\xd8druga klatka\r\n\r\nz pustymi wierszami\xff\xd9")} {
		fmt.Fprintf(&in, "--lpcklatka\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n", len(f))
		in.Write(f)
		in.WriteString("\r\n")
	}
	var got [][]byte
	err := readMultipart(bufio.NewReader(&in), func(b []byte) { got = append(got, b) })
	if err == nil || len(got) != 2 || !bytes.Contains(got[1], []byte("pustymi")) || got[0][len(got[0])-1] != 0xd9 {
		t.Fatalf("readMultipart: %d frames, err %v", len(got), err)
	}
	bad := bufio.NewReader(bytes.NewBufferString("--x\r\nContent-Length: abc\r\n\r\n"))
	if readMultipart(bad, func([]byte) {}) == nil {
		t.Errorf("bad Content-Length accepted")
	}
}

func TestFirstStream(t *testing.T) {
	v := dbus.MakeVariant([][]interface{}{{uint32(42), map[string]dbus.Variant{"size": dbus.MakeVariant([]interface{}{int32(1920), int32(1080)})}}})
	node, w, h, err := firstStream(v)
	if err != nil || node != 42 || w != 1920 || h != 1080 {
		t.Fatalf("firstStream = %d %v %v %v", node, w, h, err)
	}
	if _, _, _, err := firstStream(dbus.MakeVariant([][]interface{}{})); err == nil {
		t.Errorf("empty streams accepted")
	}
}

func TestWaylandSessionOverride(t *testing.T) {
	t.Setenv("LPC_EKRAN", "x11")
	t.Setenv("XDG_SESSION_TYPE", "wayland")
	if waylandSession() {
		t.Errorf("LPC_EKRAN=x11 ignored")
	}
	t.Setenv("LPC_EKRAN", "")
	if !waylandSession() {
		t.Errorf("XDG_SESSION_TYPE=wayland not detected")
	}
	t.Setenv("XDG_SESSION_TYPE", "x11")
	t.Setenv("WAYLAND_DISPLAY", "wayland-0")
	if waylandSession() {
		t.Errorf("X11 session with WAYLAND_DISPLAY taken as Wayland")
	}
}
