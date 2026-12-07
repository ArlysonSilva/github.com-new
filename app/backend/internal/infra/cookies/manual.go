package cookies

import (
	"bufio"
	"os"
	"strings"

	"meumanga/internal/domain"
)

// SetManualFile define um arquivo com cookies colados à mão. Serve para quando o
// app não consegue ler o navegador (ex.: Chrome no Windows trava o arquivo de
// cookies e usa criptografia App-Bound "v20"). O arquivo é relido a cada chamada,
// então dá para atualizar o cookie sem reiniciar o backend.
//
// Formato (uma entrada por linha; linhas vazias e começadas por # são ignoradas):
//
//	user_agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) ...
//	cf_clearance=valor-do-cookie
//	outro_cookie=valor
func (p *Provider) SetManualFile(path string) { p.manualFile = path }

// manualSession lê o arquivo manual; ok=false se ausente ou sem cf_clearance.
func (p *Provider) manualSession() (domain.Session, bool) {
	if p.manualFile == "" {
		return domain.Session{}, false
	}
	f, err := os.Open(p.manualFile)
	if err != nil {
		return domain.Session{}, false
	}
	defer f.Close()

	s := domain.Session{Cookies: map[string]string{}, UserAgent: p.userAgent}
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 64*1024), 1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(strings.TrimPrefix(sc.Text(), string(rune(0xFEFF))))
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		name, value, found := strings.Cut(line, "=")
		if !found {
			continue
		}
		name, value = strings.TrimSpace(name), strings.Trim(strings.TrimSpace(value), `"`)
		if value == "" {
			continue
		}
		if strings.EqualFold(name, "user_agent") || strings.EqualFold(name, "user-agent") {
			s.UserAgent = value
			continue
		}
		s.Cookies[name] = value
	}
	if !s.Valid() {
		return domain.Session{}, false
	}
	return s, true
}
