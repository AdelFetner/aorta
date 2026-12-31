// storm opens many MQTT connections at once, lets them talk slowly, drops them all without a
// goodbye and brings them back, and reports how the gateway copes: time to get everyone in, memory
// per connection, and whether memory comes back.
package main

import (
	"bufio"
	"encoding/binary"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

func str(s string) []byte { return append(binary.BigEndian.AppendUint16(nil, uint16(len(s))), s...) }

func packet(h byte, body []byte) []byte {
	out := []byte{h}
	for n := len(body); ; {
		c := byte(n & 127)
		if n >>= 7; n > 0 {
			c |= 128
		}
		if out = append(out, c); n == 0 {
			return append(out, body...)
		}
	}
}

func rssMB(pid string) float64 {
	b, _ := os.ReadFile("/proc/" + pid + "/statm")
	f := strings.Fields(string(b))
	if len(f) < 2 {
		return -1
	}
	n, _ := strconv.ParseFloat(f[1], 64)
	return n * float64(os.Getpagesize()) / (1 << 20)
}

func main() {
	addr := flag.String("in", "127.0.0.1:1883", "gateway")
	n := flag.Int("n", 10000, "devices")
	rounds := flag.Int("rounds", 3, "reconnect storms")
	pid := flag.String("pid", "", "gateway pid")
	clean := flag.Bool("clean", false, "clean sessions")
	flag.Parse()
	fmt.Printf("before: %.1f MB\n", rssMB(*pid))
	for r := 0; r < *rounds; r++ {
		conns := make([]net.Conn, *n)
		var failed, acks, slow atomic.Int64
		var wg sync.WaitGroup
		gate := make(chan struct{}, 512)
		start := time.Now()
		for i := range conns {
			wg.Add(1)
			gate <- struct{}{}
			go func() {
				defer func() { <-gate; wg.Done() }()
				t := time.Now()
				// Each source address has 28,000 ports, so spread out.
				d := net.Dialer{Timeout: 20 * time.Second, LocalAddr: &net.TCPAddr{IP: net.IPv4(127, 0, 1, byte(1+i/20000))}}
				c, err := d.Dial("tcp", *addr)
				if err != nil {
					failed.Add(1)
					return
				}
				flags := byte(0)
				if *clean {
					flags = 2
				}
				id := fmt.Sprintf("dev-%d", i)
				c.SetDeadline(time.Now().Add(20 * time.Second))
				c.Write(append(packet(0x10, append(append(str("MQTT"), 4, flags, 0, 120), str(id)...)),
					packet(0x82, append(append([]byte{0, 1}, str("devices/"+id+"/set")...), 1))...))
				var b [9]byte
				if _, err := io.ReadFull(c, b[:]); err != nil || b[3] != 0 {
					failed.Add(1)
					c.Close()
					return
				}
				if time.Since(t) > time.Second {
					slow.Add(1)
				}
				c.SetDeadline(time.Time{})
				conns[i] = c
			}()
		}
		wg.Wait()
		in := time.Since(start)
		start = time.Now()
		for i, c := range conns {
			if c == nil {
				continue
			}
			wg.Add(1)
			gate <- struct{}{}
			go func() {
				defer func() { <-gate; wg.Done() }()
				c.Write(packet(0x32, append(append(str(fmt.Sprintf("devices/dev-%d/telemetry", i)), 0, 9), `{"temperature":21.5}`...)))
				c.SetReadDeadline(time.Now().Add(20 * time.Second))
				var b [4]byte
				if _, err := io.ReadFull(bufio.NewReader(c), b[:]); err == nil && b[0] == 0x40 {
					acks.Add(1)
				}
			}()
		}
		wg.Wait()
		said := time.Since(start)
		full := rssMB(*pid)
		for _, c := range conns {
			if c != nil {
				c.(*net.TCPConn).SetLinger(0) // reset, as a power cut would look
				c.Close()
			}
		}
		time.Sleep(1500 * time.Millisecond)
		fmt.Printf("storm %d: %d in after %.2f s, %d failed, %d took over 1 s; %d confirmed readings in %.2f s; %.1f MB with all, %.1f MB after\n",
			r+1, *n-int(failed.Load()), in.Seconds(), failed.Load(), slow.Load(), acks.Load(), said.Seconds(), full, rssMB(*pid))
	}
}
