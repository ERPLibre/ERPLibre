#!/usr/bin/env node
// © 2026 TechnoLibre (http://www.technolibre.ca)
// License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
//
// Lanceur de Yellow Lab Tools : écrit le résultat JSON dans un fichier.
//
//   ylt-rapport.cjs <url> <sortie.json> [--device=<appareil>]
//                   [--screenshot=<capture.png>]
//
// La ligne de commande publiée de Yellow Lab Tools imprime son JSON sur la
// sortie standard et rend 0 même quand l'analyse échoue. Ce lanceur appelle
// la même fonction du paquet, écrit le JSON par un fichier voisin renommé
// ensuite (un rapport présent est donc complet), et rend 1 sur un échec.
// Le paquet se cherche dans node_modules/ à côté du lanceur, ou dans
// YLT_MODULES.
"use strict";

const fs = require("fs");
const path = require("path");

const modules = process.env.YLT_MODULES || path.join(__dirname, "node_modules");
const ylt = require(path.join(modules, "yellowlabtools"));

const positionnels = [];
const options = { device: "desktop" };
for (const argument of process.argv.slice(2)) {
  const trouve = /^--(device|screenshot)=(.+)$/.exec(argument);
  if (trouve) {
    options[trouve[1]] = trouve[2];
  } else {
    positionnels.push(argument);
  }
}
const [url, sortie] = positionnels;
if (!url || !sortie || !sortie.endsWith(".json")) {
  console.error("usage: ylt-rapport.cjs <url> <sortie.json> [--device=...]");
  process.exit(2);
}
if (options.screenshot && !options.screenshot.endsWith(".png")) {
  console.error("--screenshot doit finir par .png");
  process.exit(2);
}

ylt(url, options)
  .then(function (resultat) {
    const temporaire = sortie + ".part";
    fs.writeFileSync(temporaire, JSON.stringify(resultat, null, 2));
    fs.renameSync(temporaire, sortie);
    process.exit(0);
  })
  .catch(function (erreur) {
    console.error(erreur && erreur.stack ? erreur.stack : erreur);
    process.exit(1);
  });
