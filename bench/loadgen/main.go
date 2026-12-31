// loadgen drives any IoT gateway from both ends: it plays the devices that
// publish over MQTT and the cloud that receives. Every reading carries the
// nanosecond it was sent at, so the same tool measures delivery and end-to-end
// latency for every gateway, whatever envelope or batching the gateway uses.
package main

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var marker = []byte(`"sent_ns":`)

type sink struct {
	mu   sync.Mutex
	lat  []int64
	got  atomic.Int64
	msgs atomic.Int64
	last atomic.Int64
	from int64 // ignore readings sent before this
}

// scan counts every reading in one upstream message.
func (s *sink) scan(b []byte) {
	now := time.Now().UnixNano()
	s.msgs.Add(1)
	var lats []int64
	n := 0
	for {
		i := bytes.Index(b, marker)
		if i < 0 {
			break
		}
		b = b[i+len(marker):]
		var v int64
		j := 0
		for j < len(b) && (b[j] == ' ' || b[j] == '"') {
			j++
		}
		for j < len(b) && b[j] >= '0' && b[j] <= '9' {
			v = v*10 + int64(b[j]-'0')
			j++
		}
		if v >= atomic.LoadInt64(&s.from) {
			n++
			lats = append(lats, now-v)
		}
	}
	if n > 0 {
		s.mu.Lock()
		s.lat = append(s.lat, lats...)
		s.mu.Unlock()
		s.got.Add(int64(n))
		s.last.Store(now)
	}
}

func readPacket(r *bufio.Reader, buf []byte) (byte, []byte, error) {
	h, err := r.ReadByte()
	if err != nil {
		return 0, nil, err
	}
	n, shift := 0, 0
	for {
		c, err := r.ReadByte()
		if err != nil {
			return 0, nil, err
		}
		n |= int(c&0x7f) << shift
		shift += 7
		if c < 0x80 {
			break
		}
	}
	if cap(buf) < n {
		buf = make([]byte, n)
	}
	buf = buf[:n]
	_, err = io.ReadFull(r, buf)
	return h, buf, err
}

// serveMQTT is a minimal broker front: it accepts anything and acks it.
func (s *sink) serveMQTT(c net.Conn) {
	defer c.Close()
	r := bufio.NewReaderSize(c, 1<<18)
	w := bufio.NewWriterSize(c, 1<<16)
	var buf []byte
	v5 := false
	for {
		h, p, err := readPacket(r, buf)
		if err != nil {
			return
		}
		buf = p
		switch h >> 4 {
		case 1:
			v5 = p[6] == 5
			if v5 {
				w.Write([]byte{0x20, 3, 0, 0, 0})
			} else {
				w.Write([]byte{0x20, 2, 0, 0})
			}
		case 3:
			tl := int(binary.BigEndian.Uint16(p))
			name := string(p[2 : 2+tl])
			rest := p[2+tl:]
			if q := h >> 1 & 3; q > 0 {
				op := byte(0x40)
				if q == 2 {
					op = 0x50
				}
				w.Write([]byte{op, 2, rest[0], rest[1]})
				rest = rest[2:]
			}
			// ThingsBoard's gateway sends nothing until its server states its limits.
			if id, ok := strings.CutPrefix(name, "v1/devices/me/rpc/request/"); ok {
				reply := mqttString("v1/devices/me/rpc/response/" + id)
				if v5 {
					reply = append(reply, 0) // no properties
				}
				w.Write(packet(0x30, append(reply,
					`{"maxPayloadSize":65536,"maxInflightMessages":1000,"rateLimits":{},"gatewayRateLimits":{}}`...)))
			}
			s.scan(rest)
		case 6:
			w.Write([]byte{0x70, 2, p[0], p[1]})
		case 8:
			if v5 {
				w.Write([]byte{0x90, 4, p[0], p[1], 0, 1})
			} else {
				w.Write([]byte{0x90, 3, p[0], p[1], 1})
			}
		case 12:
			w.Write([]byte{0xd0, 0})
		case 14:
			return
		}
		if r.Buffered() == 0 {
			if w.Flush() != nil {
				return
			}
		}
	}
}

func mqttString(s string) []byte {
	return append(binary.BigEndian.AppendUint16(nil, uint16(len(s))), s...)
}

func packet(h byte, body []byte) []byte {
	out := []byte{h}
	n := len(body)
	for {
		c := byte(n & 0x7f)
		n >>= 7
		if n > 0 {
			c |= 0x80
		}
		out = append(out, c)
		if n == 0 {
			break
		}
	}
	return append(out, body...)
}

func dialMQTT(addr, id string) (net.Conn, *bufio.Reader, error) {
	c, err := net.Dial("tcp", addr)
	if err != nil {
		return nil, nil, err
	}
	b := append(mqttString("MQTT"), 4, 2, 0, 60)
	if _, err = c.Write(packet(0x10, append(b, mqttString(id)...))); err != nil {
		return nil, nil, err
	}
	r := bufio.NewReader(c)
	h, p, err := readPacket(r, nil)
	if err != nil || h>>4 != 2 || p[1] != 0 {
		return nil, nil, fmt.Errorf("connect refused: %x %x %v", h, p, err)
	}
	return c, r, nil
}

type usage struct{ cpu, rssMB float64 }

func procUsage(pids []string) usage {
	var u usage
	for _, p := range pids {
		b, err := os.ReadFile("/proc/" + p + "/stat")
		if err != nil {
			continue
		}
		f := strings.Fields(string(b[bytes.LastIndexByte(b, ')')+1:]))
		ut, _ := strconv.ParseFloat(f[11], 64)
		st, _ := strconv.ParseFloat(f[12], 64)
		rss, _ := strconv.ParseFloat(f[21], 64)
		u.cpu += (ut + st) / 100
		u.rssMB += rss * float64(os.Getpagesize()) / (1 << 20)
	}
	return u
}

func main() {
	in := flag.String("in", "127.0.0.1:1883", "MQTT address the devices publish to")
	sinkAddr := flag.String("sink", ":2883", "address of the upstream MQTT sink")
	httpAddr := flag.String("sink-http", ":2880", "address of the upstream HTTP sink")
	conns := flag.Int("conns", 50, "device connections")
	rates := flag.String("rates", "1000", "total messages per second, one step per value (0 = as fast as possible)")
	dur := flag.Duration("dur", 5*time.Second, "length of each step")
	qos := flag.Int("qos", 0, "publish QoS (0 or 1)")
	inflight := flag.Int("inflight", 64, "unacknowledged QoS 1 messages per connection")
	topic := flag.String("topic", "devices/%d/telemetry", "publish topic, %d is the device")
	pids := flag.String("pids", "", "comma-separated gateway pids to meter")
	ready := flag.Duration("ready", 60*time.Second, "how long to wait for the first reading to come through")
	stop := flag.Bool("stop", true, "stop at the first step that loses readings")
	subscribe := flag.String("subscribe", "", "measure a broker instead: subscribe to every device at this address")
	maxLoss := flag.Float64("max-loss", 1, "percentage of lost readings that ends the ramp")
	flag.Parse()

	s := &sink{}
	l, err := net.Listen("tcp", *sinkAddr)
	if err != nil {
		log.Fatal(err)
	}
	go func() {
		for {
			c, err := l.Accept()
			if err != nil {
				return
			}
			go s.serveMQTT(c)
		}
	}()
	go http.ListenAndServe(*httpAddr, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		s.scan(b)
		w.WriteHeader(204)
	}))

	if *subscribe != "" {
		var c net.Conn
		var r *bufio.Reader
		for t := 0; t < 50; t++ {
			if c, r, err = dialMQTT(*subscribe, "load-sub"); err == nil {
				break
			}
			time.Sleep(100 * time.Millisecond)
		}
		if err != nil {
			log.Fatal(err)
		}
		r = bufio.NewReaderSize(r, 1<<18)
		c.Write(packet(0x82, append(append([]byte{0, 1}, mqttString("devices/#")...), 0)))
		go func() {
			var buf []byte
			for {
				h, p, err := readPacket(r, buf)
				if err != nil {
					log.Fatal("subscriber: ", err)
				}
				buf = p
				if h>>4 == 3 {
					s.scan(p[2+int(binary.BigEndian.Uint16(p)):])
				}
			}
		}()
	}

	type dev struct {
		c     net.Conn
		slots chan struct{}
	}
	devs := make([]dev, *conns)
	for i := range devs {
		var c net.Conn
		var r *bufio.Reader
		for t := 0; ; t++ {
			c, r, err = dialMQTT(*in, fmt.Sprintf("load-%d", i))
			if err == nil {
				break
			}
			if t > 100 {
				log.Fatal(err)
			}
			time.Sleep(200 * time.Millisecond)
		}
		d := dev{c, make(chan struct{}, *inflight)}
		devs[i] = d
		go func() {
			var buf []byte
			for {
				h, p, err := readPacket(r, buf)
				if err != nil {
					return
				}
				buf = p
				if h>>4 == 4 {
					<-d.slots
				}
			}
		}()
	}
	build := func(out []byte, i int, seq int) []byte {
		body := mqttString(fmt.Sprintf(*topic, i))
		if *qos > 0 {
			body = binary.BigEndian.AppendUint16(body, uint16(seq%65535+1))
		}
		body = fmt.Appendf(body, `{"device":"dev-%d","seq":%d,"sent_ns":%d,"temperature":%d.%d,"humidity":%d.5,"status":"ok"}`,
			i, seq, time.Now().UnixNano(), 20+seq%10, seq%10, 40+seq%20)
		return append(out, packet(0x30|byte(*qos)<<1, body)...)
	}

	// Wait for the path to be open end to end.
	t0 := time.Now()
	for s.got.Load() == 0 {
		if time.Since(t0) > *ready {
			fmt.Println(`{"error":"nothing came through"}`)
			os.Exit(1)
		}
		if *qos > 0 {
			devs[0].slots <- struct{}{}
		}
		devs[0].c.Write(build(nil, 0, 0))
		time.Sleep(100 * time.Millisecond)
	}
	time.Sleep(time.Second)

	var pl []string
	if *pids != "" {
		pl = strings.Split(*pids, ",")
	}
	enc := json.NewEncoder(os.Stdout)
	for _, rs := range strings.Split(*rates, ",") {
		rate, _ := strconv.Atoi(rs)
		s.mu.Lock()
		s.lat = s.lat[:0]
		s.mu.Unlock()
		s.got.Store(0)
		s.msgs.Store(0)
		start := time.Now()
		atomic.StoreInt64(&s.from, start.UnixNano())
		u0 := procUsage(pl)
		var sent atomic.Int64
		var wg sync.WaitGroup
		for i := range devs {
			wg.Add(1)
			go func() {
				defer wg.Done()
				d := devs[i]
				var out []byte
				for seq := 0; ; {
					el := time.Since(start)
					if el >= *dur {
						return
					}
					due := seq + 32
					if rate > 0 {
						due = int(float64(rate) / float64(*conns) * (el.Seconds() + float64(i)/float64(*conns)*0.001))
					}
					out = out[:0]
					n := 0
					for seq < due && n < 256 {
						if *qos > 0 {
							select {
							case d.slots <- struct{}{}:
							default:
								due = seq
								continue
							}
						}
						out = build(out, i, seq)
						seq++
						n++
					}
					if n > 0 {
						if _, err := d.c.Write(out); err != nil {
							log.Printf("device %d: %v", i, err)
							return
						}
						sent.Add(int64(n))
					}
					if rate > 0 || n == 0 {
						time.Sleep(500 * time.Microsecond)
					}
				}
			}()
		}
		wg.Wait()
		sendTime := time.Since(start)
		for idle := time.Now(); s.got.Load() < sent.Load(); time.Sleep(5 * time.Millisecond) {
			if last := time.Unix(0, s.last.Load()); last.After(idle) {
				idle = last
			}
			if time.Since(idle) > 2*time.Second || time.Since(start) > *dur*3 {
				break
			}
		}
		u1 := procUsage(pl)
		s.mu.Lock()
		lat := append([]int64(nil), s.lat...)
		s.mu.Unlock()
		sort.Slice(lat, func(a, b int) bool { return lat[a] < lat[b] })
		pct := func(p float64) float64 {
			if len(lat) == 0 {
				return -1
			}
			return float64(lat[int(p*float64(len(lat)-1))]/1000) / 1000
		}
		end := time.Unix(0, s.last.Load()).Sub(start)
		if end < sendTime {
			end = sendTime
		}
		got := s.got.Load()
		res := map[string]any{
			"target_rate": rate, "sent": sent.Load(), "received": got,
			"offered_per_s":   int(float64(sent.Load()) / sendTime.Seconds()),
			"delivered_per_s": int(float64(got) / end.Seconds()),
			"loss_pct":        100 * float64(sent.Load()-got) / float64(max(sent.Load(), 1)),
			"p50_ms":          pct(.5), "p99_ms": pct(.99), "max_ms": pct(1),
			"upstream_msgs": s.msgs.Load(), "cpu_s": u1.cpu - u0.cpu, "rss_mb": int(u1.rssMB*10) / 10,
			"us_cpu_per_msg": (u1.cpu - u0.cpu) * 1e6 / float64(max(got, 1)),
		}
		enc.Encode(res)
		if *stop && 100*float64(sent.Load()-got) > *maxLoss*float64(sent.Load()) {
			break
		}
	}
}
