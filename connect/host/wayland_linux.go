//go:build linux

package main

// Screen and input under Wayland (Ubuntu 22.04+, Fedora, KDE): a program cannot read the screen or
// move the mouse by itself there. It asks the desktop portal (xdg-desktop-portal) for a "remote
// desktop" session: the system shows its own window "Allow remote interaction / share screen", the
// person at this computer agrees once, and the portal gives a PipeWire stream with the screen and
// lets us send mouse and keyboard events. With persist_mode=2 the portal also returns a token, so the
// next session can start without asking again (GNOME 46+/KDE 6; older desktops ask every time).
//
// Frames are turned into JPEG by GStreamer (gst-launch-1.0 with pipewiresrc, packages
// gstreamer1.0-tools and gstreamer1.0-pipewire), so the "video" channel stays the same as on Windows.
// The portal session starts with the first frame a controller asks for and ends a few seconds after
// the last controller leaves (then GNOME's "screen is shared" indicator disappears).

import (
	"bufio"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/godbus/dbus/v5"
)

const (
	portalDest = "org.freedesktop.portal.Desktop"
	portalPath = dbus.ObjectPath("/org/freedesktop/portal/desktop")
	ifaceRD    = "org.freedesktop.portal.RemoteDesktop"
	ifaceSC    = "org.freedesktop.portal.ScreenCast"
	ifaceReq   = "org.freedesktop.portal.Request"
	ifaceSess  = "org.freedesktop.portal.Session"

	wlIdleStop = 5 * time.Second // no controller and no frame asked for that long: end the portal session
)

type wlScreen struct {
	mu       sync.Mutex
	starting bool
	running  bool
	refused  bool // the person declined or the portal failed: do not ask again until all controllers leave
	conn     *dbus.Conn
	session  dbus.ObjectPath
	node     uint32
	width    float64
	height   float64
	keyboard bool
	pointer  bool
	frame    []byte
	frameAt  time.Time
	lastUse  time.Time
	gst      *exec.Cmd
}

var wl wlScreen

// waylandSession reports a Wayland desktop. LPC_EKRAN=x11 or =wayland forces one (tests).
func waylandSession() bool {
	switch os.Getenv("LPC_EKRAN") {
	case "x11":
		return false
	case "wayland":
		return true
	}
	return os.Getenv("XDG_SESSION_TYPE") == "wayland" || (os.Getenv("WAYLAND_DISPLAY") != "" && os.Getenv("XDG_SESSION_TYPE") != "x11")
}

// wlCaptureJPEG returns the newest frame from the portal stream, starting the session when needed.
func wlCaptureJPEG() ([]byte, error) {
	wl.mu.Lock()
	defer wl.mu.Unlock()
	wl.lastUse = time.Now()
	if !wl.running && !wl.starting && !wl.refused {
		wl.starting = true
		go wl.start()
	}
	if wl.frame == nil {
		return nil, errors.New("waiting for the screen from the portal")
	}
	return wl.frame, nil
}

func (w *wlScreen) start() {
	err := w.open()
	w.mu.Lock()
	w.starting = false
	if err != nil {
		w.refused = true
		w.mu.Unlock()
		log.Printf("wayland: %v", err)
		notify("LivePL Connect", "Ekran nie jest udostępniony, więc osoba pomagająca go nie widzi. Połącz się ponownie i wybierz „Udostępnij”.")
		w.stop()
		return
	}
	w.running = true
	w.mu.Unlock()
	log.Printf("wayland: screen shared (stream %d, %.0fx%.0f, keyboard %v, mouse %v)", w.node, w.width, w.height, w.keyboard, w.pointer)
}

// open runs CreateSession → SelectDevices → SelectSources → Start → OpenPipeWireRemote and starts GStreamer.
func (w *wlScreen) open() error {
	conn, err := dbus.ConnectSessionBus()
	if err != nil {
		return fmt.Errorf("session bus: %w", err)
	}
	if !conn.SupportsUnixFDs() {
		conn.Close()
		return errors.New("session bus without file descriptor passing")
	}
	w.mu.Lock()
	w.conn = conn
	w.mu.Unlock()
	obj := conn.Object(portalDest, portalPath)

	res, err := portalRequest(conn, ifaceRD+".CreateSession", map[string]dbus.Variant{
		"session_handle_token": dbus.MakeVariant(token()),
	})
	if err != nil {
		return fmt.Errorf("CreateSession: %w", err)
	}
	sh, _ := res["session_handle"].Value().(string)
	if sh == "" {
		if p, ok := res["session_handle"].Value().(dbus.ObjectPath); ok {
			sh = string(p)
		}
	}
	if sh == "" {
		return errors.New("CreateSession: no session handle")
	}
	session := dbus.ObjectPath(sh)
	w.mu.Lock()
	w.session = session
	w.mu.Unlock()
	w.watchClosed(conn, session)

	dev := map[string]dbus.Variant{"types": dbus.MakeVariant(uint32(1 | 2))} // keyboard | pointer
	if v, err := obj.GetProperty(ifaceRD + ".version"); err == nil {
		if ver, ok := v.Value().(uint32); ok && ver >= 2 {
			dev["persist_mode"] = dbus.MakeVariant(uint32(2)) // until the person revokes it
			if t := readPortalToken(); t != "" {
				dev["restore_token"] = dbus.MakeVariant(t)
			}
		}
	}
	if _, err := portalRequest(conn, ifaceRD+".SelectDevices", dev, session); err != nil {
		return fmt.Errorf("SelectDevices: %w", err)
	}

	src := map[string]dbus.Variant{
		"types":    dbus.MakeVariant(uint32(1)), // monitor
		"multiple": dbus.MakeVariant(false),
	}
	if v, err := obj.GetProperty(ifaceSC + ".AvailableCursorModes"); err == nil {
		if modes, ok := v.Value().(uint32); ok && modes&2 != 0 {
			src["cursor_mode"] = dbus.MakeVariant(uint32(2)) // pointer drawn into the picture
		}
	}
	if _, err := portalRequest(conn, ifaceSC+".SelectSources", src, session); err != nil {
		return fmt.Errorf("SelectSources: %w", err)
	}

	res, err = portalRequest(conn, ifaceRD+".Start", map[string]dbus.Variant{}, session, "")
	if err != nil {
		return fmt.Errorf("Start: %w", err)
	}
	if t, ok := res["restore_token"].Value().(string); ok && t != "" {
		writePortalToken(t)
	}
	devices, _ := res["devices"].Value().(uint32)
	node, width, height, err := firstStream(res["streams"])
	if err != nil {
		return err
	}

	var fd dbus.UnixFD
	if err := obj.Call(ifaceSC+".OpenPipeWireRemote", 0, session, map[string]dbus.Variant{}).Store(&fd); err != nil {
		return fmt.Errorf("OpenPipeWireRemote: %w", err)
	}
	pw := os.NewFile(uintptr(fd), "pipewire")

	w.mu.Lock()
	w.node, w.width, w.height = node, width, height
	w.keyboard, w.pointer = devices&1 != 0, devices&2 != 0
	w.mu.Unlock()
	go w.stream(pw, node)
	return nil
}

// stream runs GStreamer on the PipeWire stream and keeps the newest JPEG. The first pipeline limits
// the rate to 10 frames per second; if this GStreamer does not know those options, a plain one follows.
func (w *wlScreen) stream(pw *os.File, node uint32) {
	defer pw.Close()
	q := strconv.Itoa(jpegQuality)
	src := []string{"-q", "pipewiresrc", "fd=3", "path=" + strconv.FormatUint(uint64(node), 10), "!"}
	end := []string{"videoconvert", "!", "jpegenc", "quality=" + q, "!", "multipartmux", "boundary=lpcklatka", "!", "fdsink", "fd=1"}
	pipelines := [][]string{
		append(append(append([]string{}, src...), "videorate", "drop-only=true", "max-rate=10", "!"), end...),
		append(append([]string{}, src...), end...),
	}
	for i, args := range pipelines {
		started := time.Now()
		err := w.runGst(pw, args)
		w.mu.Lock()
		done := !w.running && !w.starting
		w.mu.Unlock()
		if done {
			return
		}
		log.Printf("wayland: GStreamer ended: %v", err)
		if time.Since(started) > 5*time.Second || i == len(pipelines)-1 {
			break
		}
	}
	notify("LivePL Connect", "Nie mogę odczytać obrazu ekranu (GStreamer z obsługą PipeWire). Zainstaluj pakiety gstreamer1.0-tools i gstreamer1.0-pipewire.")
	w.mu.Lock()
	w.refused = true
	w.mu.Unlock()
	w.stop()
}

func (w *wlScreen) runGst(pw *os.File, args []string) error {
	cmd := exec.Command("gst-launch-1.0", args...)
	cmd.ExtraFiles = []*os.File{pw} // fd 3 in GStreamer
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
	var errBuf strings.Builder
	cmd.Stderr = &limitedWriter{w: &errBuf, n: 4096}
	out, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	w.mu.Lock()
	w.gst = cmd
	w.mu.Unlock()
	readErr := readMultipart(bufio.NewReaderSize(out, 1<<20), func(jpg []byte) {
		w.mu.Lock()
		w.frame = jpg
		w.frameAt = time.Now()
		w.mu.Unlock()
	})
	_ = cmd.Process.Kill()
	waitErr := cmd.Wait()
	if s := strings.TrimSpace(errBuf.String()); s != "" {
		return fmt.Errorf("%v / %v: %s", readErr, waitErr, s)
	}
	return fmt.Errorf("%v / %v", readErr, waitErr)
}

// readMultipart reads multipartmux output: "--boundary", headers with Content-Length, an empty line, data.
func readMultipart(r *bufio.Reader, onFrame func([]byte)) error {
	for {
		length := -1
		for {
			line, err := r.ReadString('\n')
			if err != nil {
				return err
			}
			line = strings.TrimRight(line, "\r\n")
			if line == "" {
				if length >= 0 {
					break
				}
				continue // empty line between parts
			}
			if k, v, ok := strings.Cut(line, ":"); ok && strings.EqualFold(strings.TrimSpace(k), "Content-Length") {
				n, err := strconv.Atoi(strings.TrimSpace(v))
				if err != nil || n <= 0 || n > 64<<20 {
					return fmt.Errorf("bad Content-Length %q", v)
				}
				length = n
			}
		}
		buf := make([]byte, length)
		if _, err := io.ReadFull(r, buf); err != nil {
			return err
		}
		onFrame(buf)
	}
}

// stop ends GStreamer and the portal session (GNOME's "screen shared" indicator goes away).
func (w *wlScreen) stop() {
	w.mu.Lock()
	gst, conn, session := w.gst, w.conn, w.session
	w.gst, w.conn, w.session = nil, nil, ""
	w.running = false
	w.frame = nil
	w.mu.Unlock()
	if gst != nil && gst.Process != nil {
		_ = gst.Process.Kill()
	}
	if conn != nil {
		if session != "" {
			_ = conn.Object(portalDest, session).Call(ifaceSess+".Close", 0).Err
		}
		_ = conn.Close()
	}
}

// watchClosed notices when the person stops sharing from the desktop (e.g. GNOME's top bar).
func (w *wlScreen) watchClosed(conn *dbus.Conn, session dbus.ObjectPath) {
	_ = conn.AddMatchSignal(dbus.WithMatchObjectPath(session), dbus.WithMatchInterface(ifaceSess), dbus.WithMatchMember("Closed"))
	ch := make(chan *dbus.Signal, 4)
	conn.Signal(ch)
	go func() {
		for s := range ch {
			if s.Path == session && s.Name == ifaceSess+".Closed" {
				log.Printf("wayland: sharing stopped on this computer")
				w.mu.Lock()
				w.refused = true // do not ask again during this connection
				w.mu.Unlock()
				w.stop()
				return
			}
		}
	}()
}

// wlIdleWatch ends the portal session when nobody is connected any more and lets the next
// connection ask again after a refusal.
func wlIdleWatch() {
	for range time.Tick(2 * time.Second) {
		wl.mu.Lock()
		idle := time.Since(wl.lastUse) > wlIdleStop && sessionCount() == 0
		active := wl.running || wl.conn != nil
		if idle {
			wl.refused = false
		}
		wl.mu.Unlock()
		if idle && active {
			log.Printf("wayland: no controller, closing the screen-sharing session")
			wl.stop()
		}
	}
}

// ----- input through the portal ------------------------------------------------------------------

func (w *wlScreen) send(method string, args ...interface{}) {
	w.mu.Lock()
	conn, session, running := w.conn, w.session, w.running
	w.mu.Unlock()
	if !running || conn == nil {
		return
	}
	all := append([]interface{}{session, map[string]dbus.Variant{}}, args...)
	_ = conn.Object(portalDest, portalPath).Go(ifaceRD+"."+method, dbus.FlagNoReplyExpected, nil, all...)
}

func wlMove(fx, fy float64) {
	wl.mu.Lock()
	node, wd, ht, ok := wl.node, wl.width, wl.height, wl.pointer
	wl.mu.Unlock()
	if !ok || wd <= 0 || ht <= 0 {
		return
	}
	wl.send("NotifyPointerMotionAbsolute", node, clamp01(fx)*(wd-1), clamp01(fy)*(ht-1))
}

func wlButton(button int, down bool) {
	wl.send("NotifyPointerButton", buttonEvdev(button), boolState(down))
}

func wlWheel(delta int) {
	if steps := wheelSteps(delta); steps != 0 {
		wl.send("NotifyPointerAxisDiscrete", uint32(0), int32(steps))
	}
}

func wlKey(vk int, down bool) {
	if code := evdevKey(vk); code > 0 {
		wl.send("NotifyKeyboardKeycode", int32(code), boolState(down))
	}
}

func wlType(s string) {
	for _, r := range s {
		if r == '\r' {
			continue
		}
		ks := int32(runeKeysym(r))
		wl.send("NotifyKeyboardKeysym", ks, uint32(1))
		wl.send("NotifyKeyboardKeysym", ks, uint32(0))
	}
}

func boolState(down bool) uint32 {
	if down {
		return 1
	}
	return 0
}

// ----- portal requests ---------------------------------------------------------------------------

// portalRequest calls a portal method that answers through a Request object and waits for its
// Response signal. options is the last argument (a{sv}); handle_token is added here.
func portalRequest(conn *dbus.Conn, method string, options map[string]dbus.Variant, args ...interface{}) (map[string]dbus.Variant, error) {
	tok := token()
	options["handle_token"] = dbus.MakeVariant(tok)
	sender := strings.ReplaceAll(strings.TrimPrefix(conn.Names()[0], ":"), ".", "_")
	path := dbus.ObjectPath("/org/freedesktop/portal/desktop/request/" + sender + "/" + tok)
	if err := conn.AddMatchSignal(dbus.WithMatchObjectPath(path), dbus.WithMatchInterface(ifaceReq), dbus.WithMatchMember("Response")); err != nil {
		return nil, err
	}
	defer conn.RemoveMatchSignal(dbus.WithMatchObjectPath(path), dbus.WithMatchInterface(ifaceReq), dbus.WithMatchMember("Response"))
	ch := make(chan *dbus.Signal, 8)
	conn.Signal(ch)
	defer conn.RemoveSignal(ch)

	// arguments in portal order: CreateSession(options), Select…(session, options), Start(session, parent_window, options)
	all := append(append([]interface{}{}, args...), options)
	var handle dbus.ObjectPath
	if err := conn.Object(portalDest, portalPath).Call(method, 0, all...).Store(&handle); err != nil {
		return nil, err
	}
	// the person may need a while to read the system window and agree
	timeout := time.After(3 * time.Minute)
	for {
		select {
		case s := <-ch:
			if s == nil || (s.Path != path && s.Path != handle) || s.Name != ifaceReq+".Response" || len(s.Body) < 2 {
				continue
			}
			code, _ := s.Body[0].(uint32)
			results, _ := s.Body[1].(map[string]dbus.Variant)
			switch code {
			case 0:
				return results, nil
			case 1:
				return nil, errors.New("the person at this computer did not agree")
			default:
				return nil, fmt.Errorf("portal answered %d", code)
			}
		case <-timeout:
			_ = conn.Object(portalDest, handle).Call(ifaceReq+".Close", 0).Err
			return nil, errors.New("no answer from the portal")
		}
	}
}

// firstStream reads node id and size of the first stream from Start's results: a(ua{sv}).
func firstStream(v dbus.Variant) (node uint32, w, h float64, err error) {
	list, ok := v.Value().([][]interface{})
	if !ok || len(list) == 0 || len(list[0]) < 2 {
		return 0, 0, 0, errors.New("Start: no screen stream")
	}
	node, ok = list[0][0].(uint32)
	if !ok {
		return 0, 0, 0, errors.New("Start: bad stream")
	}
	if props, ok := list[0][1].(map[string]dbus.Variant); ok {
		if size, ok := props["size"].Value().([]interface{}); ok && len(size) == 2 {
			sw, _ := size[0].(int32)
			sh, _ := size[1].(int32)
			w, h = float64(sw), float64(sh)
		}
	}
	return node, w, h, nil
}

func token() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return "lpc" + hex.EncodeToString(b)
}

func readPortalToken() string {
	if portalTokenFile == "" {
		return ""
	}
	b, err := os.ReadFile(portalTokenFile)
	if err != nil {
		return ""
	}
	t := strings.TrimSpace(string(b))
	if len(t) > 512 {
		return ""
	}
	return t
}

func writePortalToken(t string) {
	if portalTokenFile == "" {
		return
	}
	tmp := portalTokenFile + ".tmp"
	if os.WriteFile(tmp, []byte(t), 0o600) == nil {
		_ = os.Rename(tmp, portalTokenFile)
	}
}

type limitedWriter struct {
	w io.Writer
	n int
}

func (l *limitedWriter) Write(p []byte) (int, error) {
	if l.n > 0 {
		k := len(p)
		if k > l.n {
			k = l.n
		}
		_, _ = l.w.Write(p[:k])
		l.n -= k
	}
	return len(p), nil
}
