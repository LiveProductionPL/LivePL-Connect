// Kontroler testowy LivePL Connect (tylko do prób, np. na Ubuntu GitHuba): łączy się z pomocnikiem
// tak jak okno programu albo strona connect.livepl.eu, zapisuje pierwszą klatkę obrazu do pliku JPEG
// i wysyła ruch myszy oraz tekst. ID i hasło czyta z pliku -idfile, który zapisuje pomocnik.
//
//	go run ./narzedzia/kontroler-testowy -server ws://127.0.0.1:7000/ws -idfile /tmp/id.json -out klatka.jpg -mysz 0.25,0.75 -tekst "Zażółć"
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"image/jpeg"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"
	"github.com/pion/webrtc/v4"
)

type msg struct {
	Type     string          `json:"type"`
	ID       string          `json:"id,omitempty"`
	Password string          `json:"password,omitempty"`
	To       string          `json:"to,omitempty"`
	From     string          `json:"from,omitempty"`
	Data     json.RawMessage `json:"data,omitempty"`
	Error    string          `json:"error,omitempty"`
}

func main() {
	server := flag.String("server", "ws://127.0.0.1:7000/ws", "serwer pośredniczący")
	idfile := flag.String("idfile", "", "plik {id, pass} pomocnika (może być wzorzec, np. /run/user/1000/livepl-connect-*.json)")
	out := flag.String("out", "klatka.jpg", "tu zapisać pierwszą klatkę")
	mysz := flag.String("mysz", "", "przesuń mysz do x,y (0..1)")
	tekst := flag.String("tekst", "", "wpisz ten tekst (jak klawiatura telefonu)")
	stale := flag.String("haslo", "", "to hasło zamiast hasła z pliku (np. stałe hasło komputera)")
	czas := flag.Duration("czas", 60*time.Second, "najdłużej tyle")
	flag.Parse()
	log.SetFlags(0)
	koniec := time.Now().Add(*czas)

	id, haslo := czytajId(*idfile, koniec)
	if *stale != "" {
		haslo = *stale
	}
	log.Printf("ID %s, łączę z %s", id, *server)
	ws, _, err := websocket.DefaultDialer.Dial(*server, nil)
	if err != nil {
		log.Fatalf("serwer: %v", err)
	}
	var wsMu sync.Mutex // kandydaci ICE przychodzą z innych wątków niż odpowiedź
	wyslij := func(m msg) {
		b, _ := json.Marshal(m)
		wsMu.Lock()
		defer wsMu.Unlock()
		if err := ws.WriteMessage(websocket.TextMessage, b); err != nil {
			log.Fatalf("wysyłanie: %v", err)
		}
	}
	wyslij(msg{Type: "connect", ID: id, Password: haslo})

	klatka := make(chan []byte, 1)
	ctrlGotowy := make(chan *webrtc.DataChannel, 1)
	var pc *webrtc.PeerConnection
	var host string
	go func() {
		time.Sleep(time.Until(koniec))
		log.Fatalf("BŁĄD: brak klatki w %v", *czas)
	}()
	go func() {
		for {
			_, b, err := ws.ReadMessage()
			if err != nil {
				return
			}
			var m msg
			if json.Unmarshal(b, &m) != nil {
				continue
			}
			switch m.Type {
			case "error":
				log.Fatalf("BŁĄD od pomocnika: %s", m.Error)
			case "offer":
				host = m.From
				pc, err = webrtc.NewPeerConnection(webrtc.Configuration{})
				if err != nil {
					log.Fatalf("WebRTC: %v", err)
				}
				pc.OnICECandidate(func(c *webrtc.ICECandidate) {
					if c != nil {
						d, _ := json.Marshal(c.ToJSON())
						wyslij(msg{Type: "ice", To: host, Data: d})
					}
				})
				pc.OnDataChannel(func(dc *webrtc.DataChannel) {
					switch dc.Label() {
					case "video":
						czesci := map[uint32]map[uint16][]byte{}
						dc.OnMessage(func(w webrtc.DataChannelMessage) {
							if len(w.Data) < 8 {
								return
							}
							nr := binary.BigEndian.Uint32(w.Data[0:4])
							i := binary.BigEndian.Uint16(w.Data[4:6])
							razem := binary.BigEndian.Uint16(w.Data[6:8])
							if czesci[nr] == nil {
								czesci[nr] = map[uint16][]byte{}
							}
							czesci[nr][i] = append([]byte(nil), w.Data[8:]...)
							if len(czesci[nr]) == int(razem) {
								var b bytes.Buffer
								for k := uint16(0); k < razem; k++ {
									b.Write(czesci[nr][k])
								}
								delete(czesci, nr)
								select {
								case klatka <- b.Bytes():
								default:
								}
							}
						})
					case "ctrl":
						dc.OnOpen(func() { ctrlGotowy <- dc })
					}
				})
				var sd webrtc.SessionDescription
				if json.Unmarshal(m.Data, &sd) != nil || pc.SetRemoteDescription(sd) != nil {
					log.Fatalf("zła oferta")
				}
				odp, err := pc.CreateAnswer(nil)
				if err != nil || pc.SetLocalDescription(odp) != nil {
					log.Fatalf("odpowiedź: %v", err)
				}
				d, _ := json.Marshal(odp)
				wyslij(msg{Type: "answer", To: host, Data: d})
			case "ice":
				var c webrtc.ICECandidateInit
				if pc != nil && json.Unmarshal(m.Data, &c) == nil {
					_ = pc.AddICECandidate(c)
				}
			}
		}
	}()

	jpg := <-klatka
	if err := os.WriteFile(*out, jpg, 0o644); err != nil {
		log.Fatalf("zapis klatki: %v", err)
	}
	cfg, err := jpeg.DecodeConfig(bytes.NewReader(jpg))
	if err != nil {
		log.Fatalf("BŁĄD: klatka to nie JPEG: %v", err)
	}
	fmt.Printf("KLATKA OK %d bajtów %dx%d\n", len(jpg), cfg.Width, cfg.Height)

	if *mysz != "" || *tekst != "" {
		ctrl := <-ctrlGotowy
		send := func(v interface{}) { b, _ := json.Marshal(v); _ = ctrl.SendText(string(b)) }
		if *mysz != "" {
			xy := strings.Split(*mysz, ",")
			x, _ := strconv.ParseFloat(xy[0], 64)
			y, _ := strconv.ParseFloat(xy[1], 64)
			send(map[string]interface{}{"t": "m", "x": x, "y": y})
			fmt.Printf("MYSZ wysłana %.2f,%.2f\n", x, y)
		}
		if *tekst != "" {
			send(map[string]interface{}{"t": "u", "s": *tekst})
			send(map[string]interface{}{"t": "k", "vk": 0x0D, "d": true})
			send(map[string]interface{}{"t": "k", "vk": 0x0D})
			fmt.Printf("TEKST wysłany %q\n", *tekst)
		}
		time.Sleep(2 * time.Second)
	}
	if pc != nil {
		_ = pc.Close()
	}
	_ = ws.Close()
}

// czytajId czeka na plik pomocnika z ID i hasłem.
func czytajId(wzor string, koniec time.Time) (string, string) {
	for time.Now().Before(koniec) {
		pliki, _ := filepath.Glob(wzor)
		for _, p := range pliki {
			var j struct{ ID, Pass string }
			if b, err := os.ReadFile(p); err == nil && json.Unmarshal(b, &j) == nil && len(j.ID) == 9 && j.Pass != "" {
				return j.ID, j.Pass
			}
		}
		time.Sleep(300 * time.Millisecond)
	}
	log.Fatalf("BŁĄD: brak pliku z ID (%s)", wzor)
	return "", ""
}
