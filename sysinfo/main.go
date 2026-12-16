// Command sysinfo prints basic system information.
//
// It is intentionally dependency-free: everything is read from the
// standard library, /proc, /etc/os-release, and the uname syscall.
package main

import (
	"bufio"
	"fmt"
	"os"
	"runtime"
	"strconv"
	"strings"
	"syscall"
)

func main() {
	fmt.Printf("%-12s %s\n", "Host:", hostname())
	fmt.Printf("%-12s %s\n", "OS:", distro())
	fmt.Printf("%-12s %s\n", "Kernel:", kernel())
	fmt.Printf("%-12s %s\n", "Arch:", arch())
	fmt.Printf("%-12s %s\n", "CPU:", cpuModel())
	fmt.Printf("%-12s %d (%d logical)\n", "CPU cores:", runtime.NumCPU(), cpuCount())
	total, available := memory()
	used := total - available
	fmt.Printf("%-12s %s total, %s used, %s available\n",
		"Memory:", formatBytes(total), formatBytes(used), formatBytes(available))
	fmt.Printf("%-12s %s\n", "Uptime:", uptime())
	fmt.Printf("%-12s %s total, %s used, %s free\n",
		"Disk (/):", formatBytes(diskTotal()), formatBytes(diskUsed()), formatBytes(diskFree()))
}

func hostname() string {
	h, err := os.Hostname()
	if err != nil {
		return "unknown"
	}
	return h
}

// distro returns the distribution pretty name from /etc/os-release,
// falling back to the GOOS name when the file is unavailable.
func distro() string {
	f, err := os.Open("/etc/os-release")
	if err != nil {
		return runtime.GOOS
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := sc.Text()
		if name, ok := strings.CutPrefix(line, "PRETTY_NAME="); ok {
			return unquote(name)
		}
	}
	return runtime.GOOS
}

// unquote removes surrounding double quotes from an os-release value.
func unquote(s string) string {
	if len(s) >= 2 && s[0] == '"' && s[len(s)-1] == '"' {
		return s[1 : len(s)-1]
	}
	return s
}

func kernel() string {
	u := utsname()
	if u == nil {
		return "unknown"
	}
	return utsString(u.Release[:])
}

func arch() string {
	u := utsname()
	if u != nil {
		return utsString(u.Machine[:])
	}
	return runtime.GOARCH
}

func utsname() *syscall.Utsname {
	u := &syscall.Utsname{}
	if err := syscall.Uname(u); err != nil {
		return nil
	}
	return u
}

// utsString converts a NUL-terminated int8 array to a string.
func utsString(b []int8) string {
	buf := make([]byte, 0, len(b))
	for _, c := range b {
		if c == 0 {
			break
		}
		buf = append(buf, byte(c))
	}
	return string(buf)
}

// cpuModel returns the first model name listed in /proc/cpuinfo.
func cpuModel() string {
	v, ok := cpuinfo("model name")
	if !ok {
		return "unknown"
	}
	return v
}

// cpuCount returns the number of processors listed in /proc/cpuinfo.
func cpuCount() int {
	f, err := os.Open("/proc/cpuinfo")
	if err != nil {
		return 0
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	n := 0
	for sc.Scan() {
		if strings.HasPrefix(sc.Text(), "processor") {
			n++
		}
	}
	return n
}

// cpuinfo returns the value of the first line whose key matches.
func cpuinfo(key string) (string, bool) {
	f, err := os.Open("/proc/cpuinfo")
	if err != nil {
		return "", false
	}
	defer f.Close()

	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := sc.Text()
		if strings.HasPrefix(line, key) {
			if _, after, ok := strings.Cut(line, ":"); ok {
				return strings.TrimSpace(after), true
			}
		}
	}
	return "", false
}

// memory returns total and available memory in bytes.
func memory() (total, available uint64) {
	total = meminfoKB("MemTotal") * 1024
	available = meminfoKB("MemAvailable") * 1024
	return
}

// meminfoKB returns the value (in KiB) of a /proc/meminfo key.
func meminfoKB(key string) uint64 {
	f, err := os.Open("/proc/meminfo")
	if err != nil {
		return 0
	}
	defer f.Close()

	prefix := key + ":"
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := sc.Text()
		if !strings.HasPrefix(line, prefix) {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) >= 2 {
			v, _ := strconv.ParseUint(fields[1], 10, 64)
			return v
		}
	}
	return 0
}

func uptime() string {
	data, err := os.ReadFile("/proc/uptime")
	if err != nil {
		return "unknown"
	}
	fields := strings.Fields(string(data))
	if len(fields) == 0 {
		return "unknown"
	}
	secs, err := strconv.ParseFloat(fields[0], 64)
	if err != nil {
		return "unknown"
	}
	d := int64(secs)
	days := d / 86400
	hours := (d % 86400) / 3600
	mins := (d % 3600) / 60
	return fmt.Sprintf("%dd %dh %dm", days, hours, mins)
}

// statfs returns the fields of a statfs(2) call on the root filesystem.
func statfs() (*syscall.Statfs_t, bool) {
	var st syscall.Statfs_t
	if err := syscall.Statfs("/", &st); err != nil {
		return nil, false
	}
	return &st, true
}

// diskTotal/diskUsed/diskFree return bytes for the root filesystem.
func diskTotal() uint64 {
	st, ok := statfs()
	if !ok {
		return 0
	}
	return st.Blocks * uint64(st.Bsize)
}

func diskUsed() uint64 {
	st, ok := statfs()
	if !ok {
		return 0
	}
	return (st.Blocks - st.Bfree) * uint64(st.Bsize)
}

func diskFree() uint64 {
	st, ok := statfs()
	if !ok {
		return 0
	}
	return st.Bavail * uint64(st.Bsize)
}

// formatBytes renders a byte count with a binary (KiB/MiB/...) suffix.
func formatBytes(b uint64) string {
	const unit = 1024
	if b < unit {
		return fmt.Sprintf("%d B", b)
	}
	div, exp := uint64(unit), 0
	for n := b / unit; n >= unit; n /= unit {
		div *= unit
		exp++
	}
	return fmt.Sprintf("%.1f %ciB", float64(b)/float64(div), "KMGTPE"[exp])
}
