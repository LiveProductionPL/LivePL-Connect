//go:build linux

package main

// evdevKey maps a Windows virtual-key code (what the controller sends) to a Linux evdev key code
// (linux/input-event-codes.h). The portal takes evdev codes as they are, XTest takes them + 8.
// Letters, digits and punctuation are key positions, like VK codes on Windows, so the layout of
// this computer decides the character (Polish letters from a phone keyboard go through TypeText).
func evdevKey(vk int) int {
	if vk >= 'A' && vk <= 'Z' {
		return evdevLetters[vk-'A']
	}
	if vk >= '1' && vk <= '9' {
		return 2 + vk - '1' // KEY_1 = 2 … KEY_9 = 10
	}
	if vk >= 0x70 && vk <= 0x79 { // F1–F10
		return 59 + vk - 0x70
	}
	return evdevOther[vk]
}

// KEY_A, KEY_B, … KEY_Z
var evdevLetters = [26]int{30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38, 50, 49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44}

var evdevOther = map[int]int{
	0x08: 14,  // Backspace
	0x09: 15,  // Tab
	0x0D: 28,  // Enter
	0x10: 42,  // Shift
	0x11: 29,  // Ctrl
	0x12: 56,  // Alt
	0x13: 119, // Pause
	0x14: 58,  // Caps Lock
	0x1B: 1,   // Esc
	0x20: 57,  // Space
	0x21: 104, // Page Up
	0x22: 109, // Page Down
	0x23: 107, // End
	0x24: 102, // Home
	0x25: 105, // Left
	0x26: 103, // Up
	0x27: 106, // Right
	0x28: 108, // Down
	0x2C: 99,  // Print Screen
	0x2D: 110, // Insert
	0x2E: 111, // Delete
	'0':  11,  // 0
	0x5B: 125, // left Windows key (Super)
	0x5C: 126, // right Windows key
	0x5D: 127, // Menu
	0x60: 82,  // numpad 0
	0x61: 79,  // numpad 1
	0x62: 80,  // numpad 2
	0x63: 81,  // numpad 3
	0x64: 75,  // numpad 4
	0x65: 76,  // numpad 5
	0x66: 77,  // numpad 6
	0x67: 71,  // numpad 7
	0x68: 72,  // numpad 8
	0x69: 73,  // numpad 9
	0x6A: 55,  // numpad *
	0x6B: 78,  // numpad +
	0x6D: 74,  // numpad -
	0x6E: 83,  // numpad .
	0x6F: 98,  // numpad /
	0x7A: 87,  // F11
	0x7B: 88,  // F12
	0x90: 69,  // Num Lock
	0x91: 70,  // Scroll Lock
	0xA0: 42,  // left Shift
	0xA1: 54,  // right Shift
	0xA2: 29,  // left Ctrl
	0xA3: 97,  // right Ctrl
	0xA4: 56,  // left Alt
	0xA5: 100, // right Alt (AltGr: Polish letters on the host keyboard)
	0xBA: 39,  // ;
	0xBB: 13,  // =
	0xBC: 51,  // ,
	0xBD: 12,  // -
	0xBE: 52,  // .
	0xBF: 53,  // /
	0xC0: 41,  // `
	0xDB: 26,  // [
	0xDC: 43,  // \
	0xDD: 27,  // ]
	0xDE: 40,  // '
	0xE2: 86,  // < > (102nd key)
}

// runeKeysym gives the X keysym of a character: Latin-1 as it is, the rest as Unicode keysyms.
func runeKeysym(r rune) uint32 {
	switch r {
	case '\n':
		return 0xff0d // Return
	case '\t':
		return 0xff09 // Tab
	}
	if (r >= 0x20 && r <= 0x7e) || (r >= 0xa0 && r <= 0xff) {
		return uint32(r)
	}
	return 0x01000000 | uint32(r)
}

// buttonEvdev maps the controller's button (0 left, 1 right, 2 middle) to BTN_LEFT/RIGHT/MIDDLE.
func buttonEvdev(b int) int32 {
	switch b {
	case 1:
		return 0x111
	case 2:
		return 0x112
	}
	return 0x110
}

// wheelSteps turns a Windows wheel delta (120 per notch, positive = up) into notches
// in the Linux direction (positive = down). At least one notch for any non-zero delta.
func wheelSteps(delta int) int {
	if delta == 0 {
		return 0
	}
	n := delta / 120
	if n == 0 {
		if delta > 0 {
			n = 1
		} else {
			n = -1
		}
	}
	return -n
}
