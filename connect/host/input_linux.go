//go:build linux

package main

// Remote input on Linux: under Wayland through the RemoteDesktop portal (the same session that
// shares the screen, wayland_linux.go), under X11 through the XTest extension (x11_linux.go).

var onWayland = waylandSession()

// MoveMouse moves the pointer to a normalized (fx, fy) position on the shared screen.
func MoveMouse(fx, fy float64) {
	if onWayland {
		wlMove(fx, fy)
		return
	}
	x11Move(fx, fy)
}

// MouseButton presses or releases a button (0=left, 1=right, 2=middle).
func MouseButton(button int, down bool) {
	if onWayland {
		wlButton(button, down)
		return
	}
	x11Button(button, down)
}

// Wheel scrolls vertically (Windows delta: positive = up, 120 per notch).
func Wheel(delta int) {
	if onWayland {
		wlWheel(delta)
		return
	}
	x11Wheel(delta)
}

// Key presses or releases a key given as a Windows virtual-key code.
func Key(vk int, down bool) {
	if onWayland {
		wlKey(vk, down)
		return
	}
	x11Key(vk, down)
}

// TypeText types text from a phone keyboard (any language, e.g. ą ę ż).
func TypeText(s string) {
	if onWayland {
		wlType(s)
		return
	}
	x11Type(s)
}
