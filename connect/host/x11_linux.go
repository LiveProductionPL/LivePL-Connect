//go:build linux

package main

import (
	"log"
	"sync"
	"time"

	"github.com/jezek/xgb"
	"github.com/jezek/xgb/xproto"
	"github.com/jezek/xgb/xtest"
	"github.com/kbinani/screenshot"
)

// Remote input under X11 through the XTest extension (pure Go, no extra programs). Coordinates
// from the controller are normalized (0..1) over the captured screen (display 0).

var (
	xMu     sync.Mutex
	xConn   *xgb.Conn
	xRoot   xproto.Window
	xFailed time.Time
	xSpares []xproto.Keycode // keycodes with no symbols, borrowed for typing any character
)

// x11 returns the X connection, opened on first use (and again after an error, at most every 5 s).
func x11() *xgb.Conn {
	if xConn != nil {
		return xConn
	}
	if time.Since(xFailed) < 5*time.Second {
		return nil
	}
	c, err := xgb.NewConn()
	if err == nil {
		err = xtest.Init(c)
		if err != nil {
			c.Close()
		}
	}
	if err != nil {
		xFailed = time.Now()
		log.Printf("X11 input: %v", err)
		return nil
	}
	xConn = c
	xRoot = xproto.Setup(c).DefaultScreen(c).Root
	return c
}

func x11Fake(typ, detail byte, x, y int16) {
	c := x11()
	if c == nil {
		return
	}
	if err := xtest.FakeInputChecked(c, typ, detail, 0, xRoot, x, y, 0).Check(); err != nil {
		log.Printf("X11 input: %v", err)
		xConn.Close()
		xConn = nil
		xSpares = nil
	}
}

func x11Move(fx, fy float64) {
	xMu.Lock()
	defer xMu.Unlock()
	b := screenshot.GetDisplayBounds(0)
	if b.Dx() <= 0 || b.Dy() <= 0 {
		return
	}
	x := b.Min.X + int(clamp01(fx)*float64(b.Dx()-1))
	y := b.Min.Y + int(clamp01(fy)*float64(b.Dy()-1))
	x11Fake(xproto.MotionNotify, 0, int16(x), int16(y))
}

func x11Button(button int, down bool) {
	xMu.Lock()
	defer xMu.Unlock()
	detail := byte(1) // left
	switch button {
	case 1:
		detail = 3 // right
	case 2:
		detail = 2 // middle
	}
	x11Fake(pressOrRelease(down, xproto.ButtonPress, xproto.ButtonRelease), detail, 0, 0)
}

func x11Wheel(delta int) {
	xMu.Lock()
	defer xMu.Unlock()
	steps := wheelSteps(delta)
	button := byte(5) // down
	if steps < 0 {
		button = 4 // up
		steps = -steps
	}
	for i := 0; i < steps && i < 20; i++ {
		x11Fake(xproto.ButtonPress, button, 0, 0)
		x11Fake(xproto.ButtonRelease, button, 0, 0)
	}
}

func x11Key(vk int, down bool) {
	code := evdevKey(vk)
	if code <= 0 {
		return
	}
	xMu.Lock()
	defer xMu.Unlock()
	x11Fake(pressOrRelease(down, xproto.KeyPress, xproto.KeyRelease), byte(code+8), 0, 0)
}

// x11Type types any text (Polish letters from a phone keyboard too): each character goes for a moment
// on a spare key, which is then pressed, like xdotool does. Consecutive characters use different spare
// keys, so a window that reads a key a little later still sees the right letter on it.
func x11Type(s string) {
	xMu.Lock()
	defer xMu.Unlock()
	c := x11()
	if c == nil {
		return
	}
	spares := x11SpareKeys(c)
	if len(spares) == 0 {
		return
	}
	used := map[xproto.Keycode]bool{}
	n := 0
	for _, r := range s {
		if r == '\r' {
			continue
		}
		k := spares[n%len(spares)]
		n++
		ks := xproto.Keysym(runeKeysym(r))
		if xproto.ChangeKeyboardMappingChecked(c, 1, k, 2, []xproto.Keysym{ks, ks}).Check() != nil {
			break
		}
		used[k] = true
		_, _ = xproto.GetInputFocus(c).Reply() // the server has the new mapping before the key arrives
		time.Sleep(12 * time.Millisecond)
		x11Fake(xproto.KeyPress, byte(k), 0, 0)
		x11Fake(xproto.KeyRelease, byte(k), 0, 0)
		if xConn == nil {
			return
		}
		time.Sleep(12 * time.Millisecond)
	}
	time.Sleep(200 * time.Millisecond)
	for k := range used {
		_ = xproto.ChangeKeyboardMappingChecked(c, 1, k, 2, []xproto.Keysym{0, 0}).Check()
	}
}

// x11SpareKeys finds up to 8 keycodes without any symbol (from the highest, as xdotool does).
func x11SpareKeys(c *xgb.Conn) []xproto.Keycode {
	if len(xSpares) > 0 {
		return xSpares
	}
	setup := xproto.Setup(c)
	min, max := setup.MinKeycode, setup.MaxKeycode
	m, err := xproto.GetKeyboardMapping(c, min, byte(int(max)-int(min)+1)).Reply()
	if err != nil || m.KeysymsPerKeycode == 0 {
		return nil
	}
	per := int(m.KeysymsPerKeycode)
	for k := int(max); k >= int(min) && len(xSpares) < 8; k-- {
		i := (k - int(min)) * per
		if i+per > len(m.Keysyms) {
			continue
		}
		empty := true
		for _, s := range m.Keysyms[i : i+per] {
			if s != 0 {
				empty = false
				break
			}
		}
		if empty {
			xSpares = append(xSpares, xproto.Keycode(k))
		}
	}
	if len(xSpares) == 0 {
		log.Printf("X11 input: no free keycode for typing text")
	}
	return xSpares
}

func pressOrRelease(down bool, press, release byte) byte {
	if down {
		return press
	}
	return release
}

func clamp01(v float64) float64 {
	if v < 0 {
		return 0
	}
	if v > 1 {
		return 1
	}
	return v
}
