package laranja

import (
	"bufio"
	"bytes"
	"net/url"
	"os"
	"strings"
	"sync"
)

// Tokens é o login da LaranjaToons (os cookies "token" e "refresh_token").
type Tokens struct {
	Token   string
	Refresh string
}

// TokenFile guarda o login num arquivo de texto simples, no formato:
//
//	token=...
//	refresh_token=...
//
// Linhas vazias e começadas por # são ignoradas. É relido a cada chamada, então
// o usuário pode atualizar o arquivo sem reiniciar o backend.
type TokenFile struct {
	Path string
	mu   sync.Mutex
}

// Load lê o arquivo.
func (f *TokenFile) Load() (Tokens, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	data, err := os.ReadFile(f.Path)
	if err != nil {
		return Tokens{}, err
	}
	data = bytes.TrimPrefix(data, []byte{0xEF, 0xBB, 0xBF}) // BOM do Bloco de Notas
	var t Tokens
	sc := bufio.NewScanner(bytes.NewReader(data))
	sc.Buffer(make([]byte, 64*1024), 1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		v = strings.Trim(strings.TrimSpace(v), `"`)
		if dec, err := url.QueryUnescape(v); err == nil {
			v = dec // cookies copiados podem vir com %XX
		}
		switch strings.ToLower(strings.TrimSpace(k)) {
		case "token", "access_token":
			t.Token = v
		case "refresh_token", "refresh":
			t.Refresh = v
		}
	}
	return t, sc.Err()
}

// Save regrava o arquivo com os tokens renovados.
func (f *TokenFile) Save(t Tokens) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	content := "# Login da LaranjaToons usado pelo Meu Mangá (atualizado automaticamente).\r\n" +
		"# Para refazer: copie os cookies token e refresh_token do navegador (F12 > Application > Cookies).\r\n" +
		"token=" + t.Token + "\r\n" +
		"refresh_token=" + t.Refresh + "\r\n"
	tmp := f.Path + ".tmp"
	if err := os.WriteFile(tmp, []byte(content), 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, f.Path)
}
