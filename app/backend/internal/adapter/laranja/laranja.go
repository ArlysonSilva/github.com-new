// Package laranja implementa o conector da LaranjaToons (laranjatoons.com).
//
// O site é uma SPA sobre uma API JSON (api.laranjatoons.com) que exige login:
// cada chamada leva "Authorization: Bearer <token>". As páginas dos capítulos
// são imagens .webp públicas no CDN, listadas num JSON também público.
//
// O login vem de um arquivo de texto (ver tokens.go), preenchido pelo usuário com
// os cookies "token" e "refresh_token" do navegador. Quando o token expira, o
// conector renova sozinho com o refresh_token e regrava o arquivo.
package laranja

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	_ "golang.org/x/image/webp" // registra o decoder de .webp para image.Decode

	"meumanga/internal/domain"
	"meumanga/internal/infra/imageconv"
)

const (
	SourceID = "laranja"
	Host     = "laranjatoons.com"
	siteURL  = "https://laranjatoons.com"
	apiURL   = "https://api.laranjatoons.com"
	cdnURL   = "https://cdn.laranjatoons.com"
	// formatos que o próprio site usa na busca (mangá, manhwa, manhua, comic…)
	searchFormats = "1,3,4,5,13"
)

// ErrNoLogin indica que não há token salvo (arquivo vazio/ausente) ou que o
// login expirou e não pôde ser renovado.
var ErrNoLogin = errors.New("LaranjaToons: login ausente ou expirado; cole token e refresh_token em laranjatoons.txt")

// Adapter implementa domain.Source para a LaranjaToons.
type Adapter struct {
	http      *http.Client
	userAgent string
	tokens    *TokenFile
}

// New cria o conector. tokenPath é o arquivo com token/refresh_token.
func New(tokenPath, userAgent string) *Adapter {
	return &Adapter{
		http:      &http.Client{Timeout: 60 * time.Second},
		userAgent: userAgent,
		tokens:    &TokenFile{Path: tokenPath},
	}
}

// Info identifica o conector.
func (a *Adapter) Info() domain.SourceInfo {
	return domain.SourceInfo{ID: SourceID, Name: "LaranjaToons"}
}

// ── modelos da API ──────────────────────────────────────────────────────────────

type apiObra struct {
	ID        int             `json:"obr_id"`
	Nome      string          `json:"obr_nome"`
	Imagem    string          `json:"obr_imagem"`
	Status    string          `json:"obr_status"`
	Capitulos []apiCapitulo   `json:"capitulos"`
	Formato   json.RawMessage `json:"formato"`
}

type apiCapitulo struct {
	ID         int             `json:"cap_id"`
	Nome       string          `json:"cap_nome"`
	Num        float64         `json:"cap_num"`
	Tipo       string          `json:"cap_tipo"`
	UUID       string          `json:"cap_uuid"`
	ObraID     int             `json:"obr_id"`
	Volume     json.RawMessage `json:"cap_volume"`
	CriadoEm   string          `json:"cap_criado_em"`
	LancadoEm  *string         `json:"cap_lancado_em"`
	Obra       *struct{ ID int `json:"id"` } `json:"obra"`
}

type apiBusca struct {
	Data []struct {
		ID       int    `json:"id"`
		Nome     string `json:"nome"`
		Imagem   string `json:"imagem"`
		Slug     string `json:"slug"`
		Capitulos int   `json:"total_capitulos"`
		Status   *struct {
			Nome string `json:"nome"`
		} `json:"status"`
	} `json:"data"`
}

type cdnPagina struct {
	Ordem int    `json:"ordem"`
	URL   string `json:"url"`
}

// ── Source ──────────────────────────────────────────────────────────────────────

var obraLink = regexp.MustCompile(`laranjatoons\.com/(?:obra|obras)/(\d+)`)

// Search busca por texto. Aceita também um link de obra
// (https://laranjatoons.com/obra/490) ou só o número da obra.
func (a *Adapter) Search(ctx context.Context, query string) ([]domain.Manga, error) {
	q := strings.TrimSpace(query)
	id := ""
	if m := obraLink.FindStringSubmatch(q); m != nil {
		id = m[1]
	} else if _, err := strconv.Atoi(q); err == nil {
		id = q
	}
	if id != "" {
		var o apiObra
		if err := a.apiGet(ctx, "obras/"+id, &o); err != nil {
			return nil, err
		}
		return []domain.Manga{a.mangaFromObra(o)}, nil
	}

	v := url.Values{"string": {q}, "limite": {"20"}, "pagina": {"1"}, "formato": {searchFormats}}
	var res apiBusca
	if err := a.apiGet(ctx, "obras/buscar?"+v.Encode(), &res); err != nil {
		return nil, err
	}
	out := make([]domain.Manga, 0, len(res.Data))
	for _, o := range res.Data {
		status := ""
		if o.Status != nil {
			status = o.Status.Nome
		}
		slug := strconv.Itoa(o.ID)
		out = append(out, domain.Manga{
			Source:   SourceID,
			MangaID:  slug,
			Slug:     slug,
			Title:    o.Nome,
			ThumbURL: coverURL(o.ID, o.Imagem),
			Status:   status,
			URL:      siteURL + "/obra/" + slug,
		})
	}
	return out, nil
}

// Chapters lista os capítulos da obra (slug = id numérico), do mais antigo ao
// mais novo.
func (a *Adapter) Chapters(ctx context.Context, slug string) (domain.ChapterList, error) {
	var o apiObra
	if err := a.apiGet(ctx, "obras/"+url.PathEscape(slug), &o); err != nil {
		return domain.ChapterList{}, err
	}
	caps := append([]apiCapitulo(nil), o.Capitulos...)
	sort.SliceStable(caps, func(i, j int) bool { return caps[i].Num < caps[j].Num })

	chapters := make([]domain.Chapter, 0, len(caps))
	for _, c := range caps {
		num := formatNum(c.Num)
		title := ""
		if n := strings.TrimSpace(c.Nome); n != "" && n != num {
			title = n
		}
		date := c.CriadoEm
		if c.LancadoEm != nil && *c.LancadoEm != "" {
			date = *c.LancadoEm
		}
		if len(date) >= 10 {
			date = date[:10]
		}
		chapters = append(chapters, domain.Chapter{
			ID:     strconv.Itoa(c.ID),
			Number: num,
			Title:  title,
			URL:    siteURL + "/capitulo/" + strconv.Itoa(c.ID),
			Date:   date,
			Volume: rawToString(c.Volume),
		})
	}
	return domain.ChapterList{Manga: a.mangaFromObra(o), Chapters: chapters}, nil
}

// DownloadChapter baixa as páginas do capítulo (webp do CDN) e entrega JPGs
// numerados em ordem.
func (a *Adapter) DownloadChapter(ctx context.Context, ch domain.Chapter, sink domain.PageSink) error {
	var c apiCapitulo
	if err := a.apiGet(ctx, "capitulos/"+url.PathEscape(ch.ID), &c); err != nil {
		return err
	}
	if c.Tipo != "" && c.Tipo != "imagem" {
		return fmt.Errorf("capítulo %s é do tipo %q (só capítulos de imagem são suportados)", ch.Number, c.Tipo)
	}
	obraID := c.ObraID
	if obraID == 0 && c.Obra != nil {
		obraID = c.Obra.ID
	}
	if c.UUID == "" {
		return domain.ErrNoPages
	}

	pages, err := a.pageList(ctx, obraID, c.Num, c.UUID)
	if err != nil {
		return err
	}
	if len(pages) == 0 {
		return domain.ErrNoPages
	}
	sort.SliceStable(pages, func(i, j int) bool { return pages[i].Ordem < pages[j].Ordem })

	total := len(pages)
	for i, p := range pages {
		if err := ctx.Err(); err != nil {
			return err
		}
		data, err := a.fetchImage(ctx, p.URL)
		if err != nil {
			return fmt.Errorf("página %d: %w", i+1, err)
		}
		jpg, err := imageconv.ToJPEG(data)
		if err != nil {
			return fmt.Errorf("página %d: converter para jpg: %w", i+1, err)
		}
		if err := sink(domain.Page{
			Index: i + 1,
			Total: total,
			Name:  fmt.Sprintf("%03d.jpg", i+1),
			Data:  jpg,
		}); err != nil {
			return err
		}
	}
	return nil
}

// ── auxiliares ──────────────────────────────────────────────────────────────────

func (a *Adapter) mangaFromObra(o apiObra) domain.Manga {
	slug := strconv.Itoa(o.ID)
	return domain.Manga{
		Source:   SourceID,
		MangaID:  slug,
		Slug:     slug,
		Title:    o.Nome,
		ThumbURL: coverURL(o.ID, o.Imagem),
		Status:   o.Status,
		URL:      siteURL + "/obra/" + slug,
	}
}

func coverURL(id int, img string) string {
	if img == "" {
		return ""
	}
	return fmt.Sprintf("%s/obras/%d/%s", cdnURL, id, img)
}

// formatNum imita o site: 1 → "1", 1.5 → "1.5".
func formatNum(n float64) string {
	return strconv.FormatFloat(n, 'f', -1, 64)
}

func rawToString(r json.RawMessage) string {
	s := strings.TrimSpace(string(r))
	if s == "" || s == "null" {
		return ""
	}
	var str string
	if json.Unmarshal(r, &str) == nil {
		return str
	}
	return s
}

// pageList lê o JSON de páginas no CDN (mesmos caminhos que o leitor do site tenta).
func (a *Adapter) pageList(ctx context.Context, obraID int, num float64, uuid string) ([]cdnPagina, error) {
	var candidates []string
	if obraID != 0 {
		candidates = append(candidates, fmt.Sprintf("%s/obras/%d/capitulos/%s/%s.json", cdnURL, obraID, formatNum(num), uuid))
	}
	candidates = append(candidates, fmt.Sprintf("%s/capitulos/%s.json", cdnURL, uuid))

	var lastErr error = domain.ErrNoPages
	for _, u := range candidates {
		body, status, err := a.get(ctx, u, nil)
		if err != nil {
			lastErr = err
			continue
		}
		if status != http.StatusOK {
			lastErr = fmt.Errorf("lista de páginas: status %d", status)
			continue
		}
		var pages []cdnPagina
		if err := json.Unmarshal(body, &pages); err != nil {
			lastErr = err
			continue
		}
		if len(pages) > 0 {
			return pages, nil
		}
	}
	return nil, lastErr
}

func (a *Adapter) fetchImage(ctx context.Context, path string) ([]byte, error) {
	u := path
	if !strings.HasPrefix(u, "http") {
		u = cdnURL + "/" + strings.TrimPrefix(u, "/")
	}
	var lastErr error
	for attempt := 0; attempt < 3; attempt++ {
		if attempt > 0 {
			select {
			case <-ctx.Done():
				return nil, ctx.Err()
			case <-time.After(time.Duration(attempt) * 2 * time.Second):
			}
		}
		body, status, err := a.get(ctx, u, nil)
		if err != nil {
			lastErr = err
			continue
		}
		if status != http.StatusOK {
			lastErr = fmt.Errorf("status %d", status)
			continue
		}
		return body, nil
	}
	return nil, lastErr
}

// apiGet chama a API autenticada e decodifica o JSON em out. Num 401 tenta
// renovar o token uma vez.
func (a *Adapter) apiGet(ctx context.Context, path string, out any) error {
	for attempt := 0; attempt < 2; attempt++ {
		tok, err := a.tokens.Load()
		if err != nil || tok.Token == "" {
			return ErrNoLogin
		}
		body, status, err := a.get(ctx, apiURL+"/"+path, map[string]string{
			"Authorization": "Bearer " + tok.Token,
			"Accept":        "application/json",
		})
		if err != nil {
			return err
		}
		switch {
		case status == http.StatusUnauthorized && attempt == 0:
			if err := a.refresh(ctx, tok); err != nil {
				return err
			}
			continue
		case status == http.StatusUnauthorized:
			return ErrNoLogin
		case status == http.StatusTooManyRequests:
			return fmt.Errorf("LaranjaToons: muitas requisições (429), espere um pouco")
		case status != http.StatusOK:
			return fmt.Errorf("LaranjaToons: %s respondeu %d: %s", path, status, snippet(body))
		}
		if err := json.Unmarshal(body, out); err != nil {
			return fmt.Errorf("LaranjaToons: resposta inesperada de %s: %w", path, err)
		}
		return nil
	}
	return ErrNoLogin
}

// refresh troca o refresh_token por um token novo (o mesmo que o site faz) e
// regrava o arquivo.
func (a *Adapter) refresh(ctx context.Context, tok Tokens) error {
	if tok.Refresh == "" {
		return ErrNoLogin
	}
	payload, _ := json.Marshal(map[string]string{"refresh_token": tok.Refresh})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, apiURL+"/auth/refresh", strings.NewReader(string(payload)))
	if err != nil {
		return err
	}
	a.setCommon(req)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json")
	resp, err := a.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if resp.StatusCode != http.StatusOK && resp.StatusCode != http.StatusCreated {
		return ErrNoLogin
	}
	var r struct {
		Data         *refreshData `json:"data"`
		AccessToken  string       `json:"access_token"`
		Token        string       `json:"token"`
		RefreshToken string       `json:"refresh_token"`
	}
	if err := json.Unmarshal(body, &r); err != nil {
		return ErrNoLogin
	}
	d := refreshData{AccessToken: r.AccessToken, Token: r.Token, RefreshToken: r.RefreshToken}
	if r.Data != nil {
		d = *r.Data
	}
	newTok := d.AccessToken
	if newTok == "" {
		newTok = d.Token
	}
	if newTok == "" {
		return ErrNoLogin
	}
	tok.Token = newTok
	if d.RefreshToken != "" {
		tok.Refresh = d.RefreshToken
	}
	return a.tokens.Save(tok)
}

type refreshData struct {
	AccessToken  string `json:"access_token"`
	Token        string `json:"token"`
	RefreshToken string `json:"refresh_token"`
}

func (a *Adapter) setCommon(req *http.Request) {
	req.Header.Set("User-Agent", a.userAgent)
	req.Header.Set("Origin", siteURL)
	req.Header.Set("Referer", siteURL+"/")
	req.Header.Set("Accept-Language", "pt-BR,pt;q=0.9")
}

func (a *Adapter) get(ctx context.Context, u string, headers map[string]string) ([]byte, int, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return nil, 0, err
	}
	a.setCommon(req)
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := a.http.Do(req)
	if err != nil {
		return nil, 0, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	return body, resp.StatusCode, err
}

func snippet(b []byte) string {
	s := strings.TrimSpace(string(b))
	if len(s) > 200 {
		s = s[:200] + "…"
	}
	return s
}
