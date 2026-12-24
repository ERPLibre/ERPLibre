// © 2026 TechnoLibre (http://www.technolibre.ca)
// License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

package main

import (
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"net/url"
	"strings"
	"testing"
)

// classesDeCleRPM groupe des URL de paquets RPM par classe d'équivalence : les
// URL d'un même groupe nomment le même fichier chez deux miroirs et doivent
// partager une clé ; deux groupes diffèrent par la version ou la distribution
// et ne doivent JAMAIS la partager. Les hôtes sont inventés, les formes de
// chemin sont celles que publient les distributions et leurs miroirs.
var classesDeCleRPM = map[string][]string{
	"fedora 44 releases": {
		"https://a.example/pub/fedora/linux/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://b.example/fedora/linux/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://c.example/fedora/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://d.example/pub/archive/fedora/linux/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://e.example/fedora-buffet/archive/fedora/linux/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://f.example/fedora-linux/releases/44/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
	},
	"fedora 43 releases": {
		"https://a.example/pub/fedora/linux/releases/43/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://d.example/pub/archive/fedora/linux/releases/43/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
	},
	"fedora 44 initiale chiffrée": {
		"https://a.example/pub/fedora/linux/releases/44/Everything/x86_64/os/Packages/3/389-ds-base-3.1.3-1.fc43.x86_64.rpm",
		"https://b.example/fedora/releases/44/Everything/x86_64/os/Packages/3/389-ds-base-3.1.3-1.fc43.x86_64.rpm",
	},
	"fedora 43 initiale chiffrée": {
		"https://a.example/pub/fedora/linux/releases/43/Everything/x86_64/os/Packages/3/389-ds-base-3.1.3-1.fc43.x86_64.rpm",
	},
	"fedora 44 débogage": {
		"https://a.example/pub/fedora/linux/releases/44/Everything/x86_64/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.x86_64.rpm",
		"https://b.example/mirror/fedora/linux/releases/44/Everything/x86_64/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.x86_64.rpm",
	},
	"fedora 43 débogage": {
		"https://a.example/pub/fedora/linux/releases/43/Everything/x86_64/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.x86_64.rpm",
	},
	"fedora 44 source": {
		"https://a.example/pub/fedora/linux/releases/44/Everything/source/tree/Packages/b/bash-5.3.0-2.fc43.src.rpm",
		"https://b.example/fedora/releases/44/Everything/source/tree/Packages/b/bash-5.3.0-2.fc43.src.rpm",
	},
	"fedora 43 source": {
		"https://a.example/pub/fedora/linux/releases/43/Everything/source/tree/Packages/b/bash-5.3.0-2.fc43.src.rpm",
	},
	"fedora 44 updates": {
		"https://a.example/pub/fedora/linux/updates/44/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
		"https://b.example/fedora-linux/updates/44/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
		"https://c.example/pub/fedora-archive/fedora/linux/updates/44/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
	},
	"fedora 45 updates": {
		"https://a.example/pub/fedora/linux/updates/45/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
	},
	"fedora 44 updates/testing": {
		"https://a.example/pub/fedora/linux/updates/testing/44/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
		"https://b.example/fedora/updates/testing/44/Everything/x86_64/Packages/n/nodejs-22.22.0-2.fc44.x86_64.rpm",
	},
	"fedora 44 updates débogage": {
		"https://a.example/pub/fedora/linux/updates/44/Everything/x86_64/debug/Packages/n/nodejs-debuginfo-22.22.0-2.fc44.x86_64.rpm",
		"https://b.example/fedora/updates/44/Everything/x86_64/debug/Packages/n/nodejs-debuginfo-22.22.0-2.fc44.x86_64.rpm",
	},
	"fedora 45 updates débogage": {
		"https://a.example/pub/fedora/linux/updates/45/Everything/x86_64/debug/Packages/n/nodejs-debuginfo-22.22.0-2.fc44.x86_64.rpm",
	},
	"fedora 45 development": {
		"https://a.example/pub/fedora/linux/development/45/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
		"https://b.example/fedora/development/45/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc43.x86_64.rpm",
	},
	"fedora-secondary 44 releases": {
		"https://a.example/fedora-linux/fedora-secondary/releases/44/Everything/s390x/os/Packages/b/bash-5.3.0-2.fc43.s390x.rpm",
		"https://b.example/pub/fedora-secondary/releases/44/Everything/s390x/os/Packages/b/bash-5.3.0-2.fc43.s390x.rpm",
		"https://c.example/pub/archive/fedora-secondary/releases/44/Everything/s390x/os/Packages/b/bash-5.3.0-2.fc43.s390x.rpm",
	},
	"fedora-secondary 45 releases": {
		"https://a.example/fedora-linux/fedora-secondary/releases/45/Everything/s390x/os/Packages/b/bash-5.3.0-2.fc43.s390x.rpm",
	},
	"fedora-secondary 44 débogage": {
		"https://a.example/fedora-linux/fedora-secondary/releases/44/Everything/s390x/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.s390x.rpm",
		"https://b.example/pub/fedora-secondary/releases/44/Everything/s390x/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.s390x.rpm",
	},
	"fedora-secondary 45 débogage": {
		"https://a.example/pub/fedora-secondary/releases/45/Everything/s390x/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.s390x.rpm",
	},
	"epel 9": {
		"https://a.example/pub/epel/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		"https://b.example/fedora-epel/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		"https://c.example/mirror/fedora-epel/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		"https://d.example/fedora-linux/epel/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		"https://e.example/pub/fedora/epel/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
	},
	"epel 10.3": {
		"https://a.example/pub/epel/10.3/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		"https://c.example/mirror/fedora-epel/10.3/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
	},
	"epel 9 testing": {
		"https://a.example/pub/epel/testing/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
	},
	// Le même chemin sous la version, chez Fedora : une autre distribution.
	"fedora 9 updates, même chemin qu'EPEL": {
		"https://a.example/pub/fedora/linux/updates/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
	},
	"fedora 9, même chemin qu'EPEL": {
		"https://a.example/pub/fedora/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
	},
	"centos stream 9": {
		"https://a.example/9-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://b.example/centos-stream/9-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://c.example/centos/9-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://d.example/pub/centos-stream/9-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
	},
	"centos stream 10": {
		"https://a.example/10-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://b.example/centos-stream/10-stream/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
	},
	"centos 7.9.2009": {
		"https://a.example/centos/7.9.2009/os/x86_64/Packages/bash-4.2.46-35.el7_9.x86_64.rpm",
		"https://b.example/pub/centos/7.9.2009/os/x86_64/Packages/bash-4.2.46-35.el7_9.x86_64.rpm",
	},
	"almalinux 9.8": {
		"https://a.example/almalinux/9.8/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://b.example/pub/almalinux/9.8/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
		"https://c.example/mirror/almalinux/9.8/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
	},
	"almalinux 9.9": {
		"https://a.example/almalinux/9.9/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm",
	},
	// AlmaLinux sous l'arborescence exacte de Rocky : seule la distribution
	// les sépare.
	"almalinux 9.8, chemin de rocky": {
		"https://a.example/almalinux/9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
	},
	"rocky 9.8": {
		"https://a.example/rocky/9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
		"https://b.example/pub/rocky/9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
		"https://c.example/pub/rocky//9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
		"https://d.example/mirror/rocky-linux/9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
		"https://e.example/vault/rocky/9.8/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
	},
	"rocky 9.9": {
		"https://a.example/rocky/9.9/BaseOS/s390x/os/Packages/b/bash-5.1.8-9.el9.s390x.rpm",
	},
	"rocky 9.8 débogage": {
		"https://a.example/pub/rocky/9.8/BaseOS/s390x/debug/tree/Packages/b/bash-debuginfo-5.1.8-9.el9.s390x.rpm",
		"https://b.example/vault/rocky/9.8/BaseOS/s390x/debug/tree/Packages/b/bash-debuginfo-5.1.8-9.el9.s390x.rpm",
	},
	"rocky 9.9 débogage": {
		"https://a.example/pub/rocky/9.9/BaseOS/s390x/debug/tree/Packages/b/bash-debuginfo-5.1.8-9.el9.s390x.rpm",
	},
	"opensuse leap 16.0": {
		"https://a.example/distribution/leap/16.0/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
		"https://b.example/opensuse/distribution/leap/16.0/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
		"https://c.example/opensuse/opensuse/distribution/leap/16.0/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
		"https://d.example/pub/opensuse-full/opensuse/distribution/leap/16.0/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
	},
	"opensuse leap 15.6": {
		"https://a.example/distribution/leap/15.6/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
		"https://b.example/opensuse/distribution/leap/15.6/repo/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
	},
	"opensuse leap 16.0 update": {
		"https://a.example/update/leap/16.0/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
		"https://b.example/opensuse/update/leap/16.0/oss/s390x/bash-5.2.37-1.1.s390x.rpm",
	},
}

// Même fichier chez deux miroirs : une clé. Autre version ou autre
// distribution : une autre clé.
func TestLaCleRPMSuitLaVersionEtLaDistribution(t *testing.T) {
	cleDuGroupe := map[string]string{}
	groupeDeLaCle := map[string]string{}
	for groupe, urls := range classesDeCleRPM {
		for _, brut := range urls {
			u, err := url.Parse(brut)
			if err != nil {
				t.Fatal(err)
			}
			if !PortableParChemin(u) {
				t.Errorf("[%s] %s n'est pas portable", groupe, brut)
				continue
			}
			if c := Classify(u); c != ClassImmutable {
				t.Errorf("[%s] %s classé %v, attendu immuable", groupe, brut, c)
			}
			cle := CleDe("GET", u)
			if premiere, ok := cleDuGroupe[groupe]; ok && premiere != cle {
				t.Errorf("[%s] deux miroirs du même fichier, deux clés :\n  %s\n  %s",
					groupe, urls[0], brut)
			}
			cleDuGroupe[groupe] = cle
			if autre, ok := groupeDeLaCle[cle]; ok && autre != groupe {
				t.Errorf("« %s » et « %s » partagent une clé : l'un recevrait"+
					" le paquet de l'autre (%s)", autre, groupe, brut)
			}
			groupeDeLaCle[cle] = groupe
		}
	}
}

// Un chemin qui ne nomme pas sa distribution, ou qui range le paquet dans
// l'espace d'un tiers, garde son hôte : rangé sans lui, il pourrait répondre
// pour une autre distribution, un autre chroot ou un autre auteur qui publie
// le même nom.
func TestUnRPMSansDistributionGardeSonHote(t *testing.T) {
	for _, chemin := range []string{
		// EPEL servi à la racine : rien ne le distingue de Fedora.
		"/9/Everything/s390x/Packages/h/htop-3.3.0-5.el9.s390x.rpm",
		// coffre d'AlmaLinux servi à la racine
		"/9.4/BaseOS/x86_64/os/Packages/bash-5.1.8-9.el9.x86_64.rpm",
		// koji : la première « version » est celle du paquet
		"/packages/bash/5.3.0/2.fc43/x86_64/bash-5.3.0-2.fc43.x86_64.rpm",
		// publication d'une forge
		"/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox-0.12.6.1-3.almalinux9.x86_64.rpm",
		// aucun segment de version
		"/pub/rpm/bash-5.3.0-2.fc44.x86_64.rpm",
		// COPR : le chroot porte distribution, version et architecture, et
		// chaque chroot construit son propre « noarch » ; le répertoire de
		// construction numéroté a la forme d'une version.
		"/results/u/p/fedora-44-x86_64/01234567-tool/tool-1.0-1.fc44.noarch.rpm",
		"/results/u/p/fedora-44-aarch64/01234567-tool/tool-1.0-1.fc44.noarch.rpm",
		"/results/u/p/fedora-43-x86_64/01234567-tool/tool-1.0-1.noarch.rpm",
		"/results/fedora/p/fedora-44-x86_64/01234567-tool/tool-1.0-1.fc44.noarch.rpm",
		"/results/u/p/centos-stream-9-x86_64/01234567-tool/tool-1.0-1.el9.noarch.rpm",
		// forge dont le propriétaire ou le dépôt porte un nom de distribution
		"/alice/fedora-tool/releases/download/1.0/fedora-tool-1.0-1.noarch.rpm",
		"/SUSE/tool/releases/download/1.0/tool-1.0-1.noarch.rpm",
		"/openSUSE/tool/releases/download/1.0/tool-1.0-1.noarch.rpm",
		"/fedora/tool/releases/download/1.0/tool-1.0-1.noarch.rpm",
		// projets d'OBS : un projet et sa branche sont deux constructions
		"/repositories/openSUSE:/Tools/15.6/noarch/osc-1.10.0-1.1.noarch.rpm",
		"/repositories/home:/alice:/branches:/openSUSE:/Tools/15.6/noarch/osc-1.10.0-1.1.noarch.rpm",
		"/repositories/home:/alice:/suse/15.6/noarch/osc-1.10.0-1.1.noarch.rpm",
		"/repositories/home:/alice:/opensuse/15.6/noarch/osc-1.10.0-1.1.noarch.rpm",
		// arbre de tiers sous une distribution
		"/centos/SIGs/9-stream/cloud/x86_64/Packages/tool-1.0-1.el9.noarch.rpm",
	} {
		a, _ := url.Parse("https://a.example" + chemin)
		b, _ := url.Parse("https://b.example" + chemin)
		if PortableParChemin(a) {
			t.Errorf("%s jugé portable", chemin)
		}
		if CleDe("GET", a) == CleDe("GET", b) {
			t.Errorf("%s : deux hôtes, une clé", chemin)
		}
		if c := Classify(a); c != ClassImmutable {
			t.Errorf("%s classé %v, attendu immuable", chemin, c)
		}
	}
}

// Un arbre roulant n'a pas de version dans son chemin : la même URL nomme le
// paquet avant et après une nouvelle signature. Il est volatile, et garde son
// hôte pour partir avec son validateur.
func TestUnRPMDArbreRoulantEstVolatile(t *testing.T) {
	for _, chemin := range []string{
		"/pub/fedora/linux/development/rawhide/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc44.x86_64.rpm",
		"/fedora-secondary/development/rawhide/Everything/s390x/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc44.s390x.rpm",
		"/opensuse/ports/zsystems/tumbleweed/repo/oss/s390x/bash-5.3.3-1.1.s390x.rpm",
		"/tumbleweed/repo/oss/x86_64/bash-5.3.3-1.1.x86_64.rpm",
		"/opensuse/ports/zsystems/update/tumbleweed/s390x/bash-5.3.3-1.2.s390x.rpm",
	} {
		a, _ := url.Parse("https://a.example" + chemin)
		b, _ := url.Parse("https://b.example" + chemin)
		if c := Classify(a); c != ClassVolatile {
			t.Errorf("%s classé %v, attendu volatile", chemin, c)
		}
		if PortableParChemin(a) {
			t.Errorf("%s jugé portable", chemin)
		}
		if CleDe("GET", a) == CleDe("GET", b) {
			t.Errorf("%s : deux hôtes, une clé", chemin)
		}
	}
	// L'index d'un arbre roulant reste ce qu'il était : la règle ne vise
	// que les paquets.
	u, _ := url.Parse("https://a.example/pub/fedora/linux/development/rawhide/Everything/x86_64/os/repodata/" +
		strings.Repeat("ab", 32) + "-primary.xml.zck")
	if c := Classify(u); c != ClassImmutable || !PortableParChemin(u) {
		t.Errorf("métadonnée par empreinte de rawhide : %v, portable %v", c, PortableParChemin(u))
	}
}

// cleSeptSegments reproduit la règle RPM précédente — les sept derniers
// segments du chemin — sous laquelle une partie du magasin est rangée.
func cleSeptSegments(methode string, u *url.URL) string {
	segments := segmentsDe(u)
	if len(segments) > 7 {
		segments = segments[len(segments)-7:]
	}
	sum := sha256.Sum256([]byte(methode + " path " + strings.Join(segments, "/")))
	return hex.EncodeToString(sum[:])
}

// Une passe range sous la clé courante les objets des DEUX règles précédentes
// — chemin entier et sept segments —, et un RPM d'arbre roulant sous la clé
// de son URL entière.
func TestReclerMigreLesClesRPMPrecedentes(t *testing.T) {
	s := &Store{Dir: t.TempDir()}
	debogage := "https://a.example/pub/fedora/linux/releases/44/Everything/x86_64/debug/tree/Packages/b/bash-debuginfo-5.3.0-2.fc43.x86_64.rpm"
	alma := "https://a.example/almalinux/9.8/BaseOS/s390x/os/Packages/bash-5.1.8-9.el9.s390x.rpm"
	rawhide := "https://a.example/pub/fedora/linux/development/rawhide/Everything/x86_64/os/Packages/b/bash-5.3.0-2.fc44.x86_64.rpm"
	ud, _ := url.Parse(debogage)
	ua, _ := url.Parse(alma)
	ur, _ := url.Parse(rawhide)
	planter(t, s, cleSeptSegments("GET", ud), debogage, "debogage")
	planter(t, s, ancienneCle("GET", ua), alma, "alma")
	planter(t, s, cleSeptSegments("GET", ur), rawhide, "rawhide")

	bilan, err := s.Recler(false)
	if err != nil {
		t.Fatal(err)
	}
	if bilan.Deplaces != 3 {
		t.Errorf("bilan %+v, attendu trois déplacements", bilan)
	}
	for brut, corps := range map[string]string{
		debogage: "debogage", alma: "alma", rawhide: "rawhide",
	} {
		u, _ := url.Parse(brut)
		if lu := lireCorps(t, s, CleDe("GET", u)); lu != corps {
			t.Errorf("%s : %q sous la clé courante", brut, lu)
		}
	}
	if CleDe("GET", ur) != Key("GET", rawhide) {
		t.Error("le RPM de rawhide ne se range pas sous son URL entière")
	}
}

// planterMeta écrit un objet de méta donné sous la clé donnée.
func planterMeta(t *testing.T, s *Store, cle string, m Meta, corps string) {
	t.Helper()
	w, err := s.NewWriter(cle, m)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := w.Write([]byte(corps)); err != nil {
		t.Fatal(err)
	}
	if err := w.Commit(int64(len(corps))); err != nil {
		t.Fatal(err)
	}
}

// Une variante porte l'URL de sa base : la passe la rangeait sous la clé de
// la base, et l'une des deux disparaissait. Elle suit désormais sa base, et
// une variante qui ne note pas son Accept reste où elle est.
func TestReclerGardeLesVariantes(t *testing.T) {
	const accept = "application/vnd.npm.install-v1+json"
	enTetes := http.Header{"Vary": {"accept-encoding, accept"}}

	t.Run("base déplacée, variante notée", func(t *testing.T) {
		s := &Store{Dir: t.TempDir()}
		brut := "https://a.example/pub/rocky/9.8/BaseOS/s390x/os/repodata/repomd.xml"
		u, _ := url.Parse(brut)
		ancienne := ancienneCle("GET", u)
		m := Meta{URL: brut, Method: "GET", Status: 200, Class: "volatile", Header: enTetes}
		planterMeta(t, s, ancienne, m, "base")
		mv := m
		mv.Accept = accept
		planterMeta(t, s, CleVariante(ancienne, accept), mv, "variante")

		bilan, err := s.Recler(false)
		if err != nil {
			t.Fatal(err)
		}
		if bilan.Deplaces != 2 || bilan.Fondus != 0 {
			t.Errorf("bilan %+v, attendu deux déplacements", bilan)
		}
		if lu := lireCorps(t, s, CleDe("GET", u)); lu != "base" {
			t.Errorf("base : %q", lu)
		}
		if lu := lireCorps(t, s, CleVariante(CleDe("GET", u), accept)); lu != "variante" {
			t.Errorf("variante : %q", lu)
		}
	})

	t.Run("variante sans Accept noté", func(t *testing.T) {
		s := &Store{Dir: t.TempDir()}
		brut := "https://registre.example/paquet"
		u, _ := url.Parse(brut)
		base := CleDe("GET", u)
		m := Meta{URL: brut, Method: "GET", Status: 200, Class: "volatile", Header: enTetes}
		planterMeta(t, s, base, m, "base")
		ancienneVariante := CleVariante(base, accept)
		planterMeta(t, s, ancienneVariante, m, "variante")

		bilan, err := s.Recler(false)
		if err != nil {
			t.Fatal(err)
		}
		if bilan.VariantesLaissees != 1 || bilan.Deplaces != 0 || bilan.Fondus != 0 {
			t.Errorf("bilan %+v, attendu une variante laissée", bilan)
		}
		if lu := lireCorps(t, s, base); lu != "base" {
			t.Errorf("base : %q", lu)
		}
		if lu := lireCorps(t, s, ancienneVariante); lu != "variante" {
			t.Errorf("variante : %q", lu)
		}
	})

	// Sans Accept noté, la base sous une ancienne clé se reconnaît à cette
	// clé (voir cleHistorique) et part ; la variante voisine reste.
	t.Run("base sous ancienne clé, variante sans Accept noté", func(t *testing.T) {
		s := &Store{Dir: t.TempDir()}
		brut := "https://a.example/pub/rocky/9.8/BaseOS/s390x/os/repodata/repomd.xml"
		u, _ := url.Parse(brut)
		ancienne := ancienneCle("GET", u)
		m := Meta{URL: brut, Method: "GET", Status: 200, Class: "volatile", Header: enTetes}
		planterMeta(t, s, ancienne, m, "base")
		ancienneVariante := CleVariante(ancienne, accept)
		planterMeta(t, s, ancienneVariante, m, "variante")

		bilan, err := s.Recler(false)
		if err != nil {
			t.Fatal(err)
		}
		if bilan.Deplaces != 1 || bilan.VariantesLaissees != 1 || bilan.Fondus != 0 {
			t.Errorf("bilan %+v, attendu un déplacement et une variante laissée", bilan)
		}
		if lu := lireCorps(t, s, CleDe("GET", u)); lu != "base" {
			t.Errorf("base : %q", lu)
		}
		if lu := lireCorps(t, s, ancienneVariante); lu != "variante" {
			t.Errorf("variante : %q", lu)
		}
	})
}

// Le service note l'Accept sur la copie qu'il range sous la variante.
func TestCopierVarianteNoteLAccept(t *testing.T) {
	s := &Store{Dir: t.TempDir()}
	m := Meta{URL: "https://registre.example/paquet", Method: "GET", Status: 200}
	planterMeta(t, s, "aa00base", m, "corps")
	if err := s.CopierVariante("aa00base", "bb00vari", "  Application/JSON "); err != nil {
		t.Fatal(err)
	}
	mv, err := s.LireMeta("bb00vari")
	if err != nil {
		t.Fatal(err)
	}
	if mv.Accept != "application/json" {
		t.Errorf("Accept noté %q", mv.Accept)
	}
	if mb, _ := s.LireMeta("aa00base"); mb.Accept != "" {
		t.Errorf("la base porte un Accept : %q", mb.Accept)
	}
}
