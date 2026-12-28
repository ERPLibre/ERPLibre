// © 2026 TechnoLibre (http://www.technolibre.ca)
// License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
)

// « --recle » range à nouveau les objets sous la clé que le service calcule
// AUJOURD'HUI.
//
// LE MANQUE QU'IL COMBLE. Quand la règle qui calcule la clé d'un fichier
// portable change (voir KeySansHote), les objets écrits sous l'ancienne règle
// restent sur le disque mais deviennent introuvables : le service les
// redemande à l'amont, et l'espace qu'ils occupent ne sert plus personne. La
// passe recalcule la clé de chaque objet depuis l'URL de son méta, quelle que
// soit la règle qui l'avait rangé, et le range sous la clé courante, sans
// rien retélécharger. Un fichier qui ne se range plus sans son hôte — un RPM
// d'arbre roulant, ou dont le chemin ne nomme pas la distribution — part de
// même sous la clé de son URL entière.
//
// ELLE FOND AUSSI LES COPIES. Un même fichier vivait sous plusieurs chemins de
// miroir, donc sous plusieurs clés ; la clé courante les réunit, et deux
// objets tombent alors au même endroit. Le plus récemment rangé est gardé —
// les octets sont les mêmes, seule la date de service les sépare — et l'autre
// rend sa place.
//
// LES VARIANTES. La copie d'une représentation choisie par Accept (voir
// CleVariante) porte l'URL de sa base : CleDe y rend la clé de la BASE, et la
// déplacer là écraserait la base ou la variante. Son méta porte l'Accept qui
// l'a choisie, et elle se range sous la variante de la clé courante de sa
// base. Une variante écrite avant que le méta porte ce champ ne dit pas son
// Accept : un objet qui annonce « Vary: Accept », sans Accept noté, hors de
// la clé courante et de toute clé de base d'une règle antérieure (voir
// cleHistorique), est une telle variante, et reste où il est — introuvable
// au pire, jamais détruit.
//
// CE QU'ELLE NE TOUCHE PAS. Un statut seul est rangé sous CleStatut, qui hache
// l'URL ENTIÈRE : la règle du chemin ne l'atteint pas, et recalculer sa clé
// avec CleDe la déplacerait là où personne ne la lit.
//
// QUAND LA LANCER. Le service doit être arrêté : la passe renomme des fichiers
// qu'il sert, et un objet déplacé entre la lecture du méta et celle du corps
// ressort en défaut de cache. Rien n'est perdu dans ce cas, mais la mesure
// d'une campagne qui tournerait en même temps ne voudrait rien dire.

// Reclassement compte ce qu'une passe a fait.
//
// Ce sont des ÉVÉNEMENTS, non des objets, et leur somme dépasse donc le nombre
// d'objets lus : une copie déjà rangée sous la clé courante est comptée
// « inchangée » quand le parcours la visite, puis « fondue » si une copie plus
// récente vient prendre sa place. Les additionner pour retrouver « lus » est
// une erreur de lecture, pas une erreur de compte.
type Reclassement struct {
	Lus        int
	Deplaces   int
	Fondus     int
	Inchanges  int
	Illisibles int
	Refus      int
	// VariantesLaissees : objets laissés en place faute de pouvoir dire s'ils
	// sont une variante ou une base (voir « LES VARIANTES »).
	VariantesLaissees int
	// OctetsRendus : ce que les copies fondues rendent au disque.
	OctetsRendus int64
}

// Ligne rend le compte en une ligne lisible.
func (r Reclassement) Ligne() string {
	return fmt.Sprintf(
		"lus %d, déplacés %d, fondus %d (%s rendus), inchangés %d,"+
			" illisibles %d, refus %d, variantes laissées %d",
		r.Lus, r.Deplaces, r.Fondus, HumanBytes(r.OctetsRendus),
		r.Inchanges, r.Illisibles, r.Refus, r.VariantesLaissees)
}

// Recler range chaque objet sous la clé courante. À blanc, rien n'est écrit et
// le compte dit ce qui bougerait.
func (s *Store) Recler(aBlanc bool) (Reclassement, error) {
	var r Reclassement
	// La liste est faite AVANT de renommer : déplacer un fichier sous un
	// répertoire que le parcours n'a pas encore visité le lui ferait
	// rencontrer deux fois.
	var metas []string
	err := filepath.Walk(s.Dir, func(p string, info os.FileInfo, err error) error {
		if err != nil || info == nil {
			return nil
		}
		if horsCasier(s.Dir, p, info) {
			return filepath.SkipDir
		}
		if !info.IsDir() && filepath.Ext(p) == ".meta" {
			metas = append(metas, p)
		}
		return nil
	})
	if err != nil && !os.IsNotExist(err) {
		return r, err
	}

	for _, chemin := range metas {
		r.Lus++
		ancienne := strings.TrimSuffix(filepath.Base(chemin), ".meta")
		m, err := s.LireMeta(ancienne)
		if err != nil {
			r.Illisibles++
			continue
		}
		// Un statut seul vit sous une clé qui porte l'hôte : la règle du
		// chemin ne le concerne pas.
		if m.StatutSeul() {
			r.Inchanges++
			continue
		}
		u, err := url.Parse(m.URL)
		if err != nil || !u.IsAbs() || u.Host == "" {
			r.Illisibles++
			continue
		}
		nouvelle := CleDe(m.Method, u)
		switch {
		case m.Accept != "":
			nouvelle = CleVariante(nouvelle, m.Accept)
		case nouvelle != ancienne && varieSurAccept(m.Header) &&
			!cleHistorique(ancienne, m.Method, u):
			r.VariantesLaissees++
			continue
		}
		if nouvelle == ancienne {
			r.Inchanges++
			continue
		}
		s.deplacer(&r, ancienne, nouvelle, m, aBlanc)
	}
	return r, nil
}

// cleHistorique dit si cle est l'une des clés de BASE qu'une règle antérieure
// a pu donner à l'URL : l'URL entière, le chemin entier, ou sa fin de quatre,
// six ou sept segments — la borne de chaque famille avant que la clé d'un RPM
// s'ancre sur sa version. Une clé de variante hache une clé de base suivie de
// l'Accept, et ne tombe sur aucune d'elles : un objet sous l'une de ces clés
// est une base, et se déplace sans risque.
func cleHistorique(cle, methode string, u *url.URL) bool {
	if cle == Key(methode, u.String()) {
		return true
	}
	// Le chemin entier, tel quel : la première règle le hachait sans en
	// retirer ni la barre de tête ni les segments vides.
	chemins := []string{u.Path}
	segments := segmentsDe(u)
	for _, borne := range []int{SegmentsDeCleArch, SegmentsDeCle, 7} {
		fin := segments
		if len(fin) > borne {
			fin = fin[len(fin)-borne:]
		}
		chemins = append(chemins, strings.Join(fin, "/"))
	}
	for _, chemin := range chemins {
		if u.RawQuery != "" {
			chemin += "?" + u.RawQuery
		}
		sum := sha256.Sum256([]byte(methode + " path " + chemin))
		if cle == hex.EncodeToString(sum[:]) {
			return true
		}
	}
	return false
}

// deplacer range un objet sous sa nouvelle clé, ou le fond dans la copie qui
// s'y trouve déjà.
//
// Le CORPS part en premier et le méta ensuite : c'est l'ordre qui publie un
// objet, et l'interrompre laisse au pire un corps sans méta — que le magasin
// ignore — plutôt qu'un méta qui promet un corps absent.
func (s *Store) deplacer(
	r *Reclassement, ancienne, nouvelle string, m *Meta, aBlanc bool,
) {
	ancienMeta, ancienCorps := s.paths(ancienne)
	nouveauMeta, nouveauCorps := s.paths(nouvelle)

	if autre, err := s.LireMeta(nouvelle); err == nil {
		// Deux chemins de miroir pour le même fichier. Le plus récemment
		// rangé reste : les octets sont les mêmes, seule leur date diffère.
		garde, rendus := autre.StoredAt, m.Size
		if m.StoredAt.After(garde) {
			rendus = autre.Size
			if !aBlanc {
				if err := s.retirerPaire(nouveauMeta, nouveauCorps); err != nil {
					r.Refus++
					return
				}
				if err := s.renommerPaire(
					ancienMeta, ancienCorps, nouveauMeta, nouveauCorps,
				); err != nil {
					r.Refus++
					return
				}
			}
			r.Deplaces++
		} else if !aBlanc {
			if err := s.retirerPaire(ancienMeta, ancienCorps); err != nil {
				r.Refus++
				return
			}
		}
		r.Fondus++
		r.OctetsRendus += rendus
		return
	}

	if !aBlanc {
		if err := os.MkdirAll(filepath.Dir(nouveauMeta), 0o755); err != nil {
			r.Refus++
			return
		}
		if err := s.renommerPaire(
			ancienMeta, ancienCorps, nouveauMeta, nouveauCorps,
		); err != nil {
			r.Refus++
			return
		}
	}
	r.Deplaces++
}

func (s *Store) renommerPaire(ancienMeta, ancienCorps, nouveauMeta, nouveauCorps string) error {
	if err := os.Rename(ancienCorps, nouveauCorps); err != nil {
		return err
	}
	return os.Rename(ancienMeta, nouveauMeta)
}

func (s *Store) retirerPaire(meta, corps string) error {
	if err := os.Remove(corps); err != nil && !os.IsNotExist(err) {
		return err
	}
	if err := os.Remove(meta); err != nil && !os.IsNotExist(err) {
		return err
	}
	return nil
}
