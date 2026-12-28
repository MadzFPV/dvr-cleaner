// Écran de DVR Cleaner : affiche l'état envoyé par ecran.py et lui renvoie les actions.
import { creerFond } from "./fond.js";

const $ = (id) => document.getElementById(id);
const racine = document.documentElement;
const media = (q) => matchMedia(q);
const nuit = media("(prefers-color-scheme: dark)"), calme = media("(prefers-reduced-motion: reduce)");
const opaque = media("(prefers-reduced-transparency: reduce)"), contraste = media("(forced-colors: active)");
let etat = null, langue = "", T = {}, apercu = 0, coupe = 50, erreurs = "", ecran = "", fond = null;

const appel = (nom, ...args) => fetch("appel", { method: "POST", body: JSON.stringify({ nom, args }) });
const texte = (id, t) => { if ($(id).textContent !== t) $(id).textContent = t; };
const t = (cle, v = {}) => (T[cle] ?? T[`${cle}.${v.n === 1 ? 1 : "n"}`] ?? cle).replace(/\{(\w+)\}/g, (_, k) => v[k] ?? "");
const horloge = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

function creer(balise, options = {}, ...enfants) {
  const e = Object.assign(document.createElement(balise), options);
  e.append(...enfants);
  return e;
}

// --- thème et fond ---------------------------------------------------------
function themer() {
  const choix = etat.apparence.theme;
  const sombre = choix === "auto" ? nuit.matches : choix === "sombre";
  const nom = sombre ? "sombre" : "clair";
  for (const b of $("themes").children) {
    const ici = b.dataset.themeChoisi === choix;
    b.setAttribute("aria-checked", ici);
    b.tabIndex = ici ? 0 : -1;
  }
  pastille($("themes"));
  if (themer.vu === nom) return;
  themer.vu = nom;
  racine.dataset.theme = nom;
  fond?.theme(nom);
  document.querySelector("meta[name=theme-color]").content = sombre ? "#0b0612" : "#f6f1f8";
  appel("theme_affiche", sombre);
}

function animer() {
  if (!etat) return;
  if (!fond) {
    try { fond = creerFond($("fond"), { theme: racine.dataset.theme, anime: false }); } catch (e) { console.warn(e); return; }
  }
  fond.anime(etat.apparence.fond && !calme.matches);
  // rien ne bouge pendant un export ou une analyse : toute la puissance leur revient
  const occupe = etat.travail || etat.ecran === "analyse" || document.hidden;
  occupe ? fond.pause() : fond.reprendre();
  suivre();
}
for (const m of [nuit, calme]) m.addEventListener("change", () => { themer(); animer(); });
document.addEventListener("visibilitychange", animer);

// --- verre : le fond le dessine lui-même sous chaque panneau ---------------
const panneaux = [...document.querySelectorAll(".verre:not(#bulle)")];
let places = "";
function poserVerres() {
  if (!fond) return;
  const liste = panneaux.filter((e) => e.checkVisibility({ visibilityProperty: true })).map((e) => {
    const r = e.getBoundingClientRect();
    return { x: r.x, y: r.y, l: r.width, h: r.height, rayon: parseFloat(getComputedStyle(e).borderTopLeftRadius) };
  });
  const cle = JSON.stringify(liste);
  if (cle !== places) { places = cle; racine.classList.toggle("verre-peint", fond.verres(liste)); }
  if (document.getAnimations().length) requestAnimationFrame(poserVerres);  // un panneau glisse : le verre le suit
}
const suivre = () => requestAnimationFrame(poserVerres);
const tailles = new ResizeObserver(suivre);
for (const e of [racine, ...panneaux]) tailles.observe(e);
for (const e of ["transitionrun", "animationstart", "click", "focusin"]) document.addEventListener(e, suivre);

// --- pastille qui glisse d'un choix à l'autre -------------------------------
function pastille(groupe) {
  const b = groupe.querySelector('[aria-checked="true"]');
  groupe.classList.toggle("vide", !b);
  if (b) for (const [k, v] of [["x", b.offsetLeft], ["y", b.offsetTop], ["l", b.offsetWidth], ["h", b.offsetHeight]]) groupe.style.setProperty(`--g${k}`, `${v}px`);
}
const places2 = new ResizeObserver((l) => l.forEach((x) => pastille(x.target)));
for (const g of document.querySelectorAll(".glisse")) places2.observe(g);

// --- bulle d'explication, au survol ou au clavier --------------------------
function bulle(b, delai) {
  clearTimeout(bulle.t);
  if (!b) return $("bulle").classList.remove("la");
  bulle.t = setTimeout(() => {
    const e = $("bulle"), r = b.getBoundingClientRect();
    e.textContent = b.ariaDescription;
    const x = Math.max(12, Math.min(innerWidth - e.offsetWidth - 12, r.x + r.width / 2 - e.offsetWidth / 2));
    e.style.setProperty("--bx", `${x}px`);
    e.style.setProperty("--by", `${innerHeight - r.y + 8}px`);
    e.style.setProperty("--bp", `${r.x + r.width / 2 - x}px`);
    e.classList.add("la");
  }, delai);
}
$("profils").addEventListener("pointerover", (ev) => { const b = ev.target.closest("button"); if (b) bulle(b, $("bulle").classList.contains("la") ? 0 : 350); });
$("profils").addEventListener("pointerleave", () => bulle());
$("profils").addEventListener("focusin", (ev) => { if (ev.target.matches(":focus-visible")) bulle(ev.target, 150); });
$("profils").addEventListener("focusout", () => bulle());

// --- réglages, construits une fois -----------------------------------------
const champs = {};
let attente = null, aEnvoyer = {};
function envoyer(cle, valeur) {
  aEnvoyer[cle] = valeur;
  clearTimeout(attente);
  attente = setTimeout(() => { appel("regler", aEnvoyer); aEnvoyer = {}; }, 70);
}
const remplir = (e) => e.style.setProperty("--p", `${100 * (e.value - e.min) / Math.max(1e-6, e.max - e.min)}%`);

function interrupteur(cible, nom, change) {
  const e = creer("input", { type: "checkbox", onchange: () => change(e.checked) });
  e.setAttribute("role", "switch");
  $(cible).append(creer("label", { className: "ligne" }, creer("span", { textContent: nom }), e));
  return e;
}
function menu(cible, nom, options, change) {
  const e = creer("select", { onchange: () => change(options[e.selectedIndex][1]) }, ...options.map(([t]) => creer("option", { textContent: t })));
  $(cible).append(creer("label", { className: "ligne" }, creer("span", { textContent: nom }), e));
  return e;
}
function traduire() {
  racine.lang = langue;
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = t(e.dataset.t);
  for (const e of document.querySelectorAll("[data-t-aria]")) e.setAttribute("aria-label", t(e.dataset.tAria));
  for (const e of document.querySelectorAll("[data-t-aide]")) { e.title = t(e.dataset.tAide); e.setAttribute("aria-label", e.title); }
  for (const g of ["g-image", "g-cadrage", "g-sortie", "g-ia", "g-look", "profils"]) $(g).replaceChildren();
  for (const k of Object.keys(champs)) delete champs[k];
  bandeau.vu = pc.vu = ecran = null;
  construire();
}
function construire() {
  for (const [cle, c] of Object.entries(etat.curseurs)) {
    const e = creer("input", { type: "range", min: c.mini, max: c.maxi, step: 1 }), o = creer("output");
    e.oninput = () => { o.value = e.value; remplir(e); envoyer(cle, +e.value); };
    champs[cle] = (v) => { if (document.activeElement !== e || !e.matches(":active")) { e.value = v; o.value = Math.round(v); remplir(e); } };
    champs[cle].e = e;
    if (cle !== "dose_ia") $("g-image").append(creer("label", { className: "ligne curseur" }, creer("span", { textContent: c.nom }), o, e));
    else champs.dose = creer("label", { className: "ligne curseur" }, creer("span", { textContent: c.nom }), o, e);
  }
  for (const [cible, cle, nom] of [["g-cadrage", "parasites", t("reglages.parasites")], ["g-cadrage", "recadrer", t("reglages.recadrer")],
    ["g-ia", "ia", t("ia.agrandir")]]) {
    const e = interrupteur(cible, nom, (x) => envoyer(cle, x));
    champs[cle] = (v) => { e.checked = v; };
    champs[cle].e = e;
  }
  $("g-ia").append(champs.dose);
  delete champs.dose;
  for (const [cle, l] of Object.entries(etat.listes)) {
    const e = menu("g-sortie", l.nom, l.options, (x) => envoyer(cle, x));
    champs[cle] = (v) => { e.selectedIndex = l.options.findIndex((o) => o[1] === v); };
    champs[cle].e = e;
  }
  champs.fond = interrupteur("g-look", t("reglages.fond"), (x) => appel("apparence", { fond: x }));
  const noms = etat.langues.map(([code, nom]) => [nom, code]);
  champs.langue = menu("g-look", t("reglages.langue"), noms, (x) => appel("apparence", { langue: x }));
  for (const [id, nom] of etat.profils) {
    const b = creer("button", { textContent: nom, onclick: () => appel("profil", id) });
    b.dataset.id = id;
    b.dataset.nom = nom;
    b.ariaDescription = t(`rendu.${id}_aide`);
    b.setAttribute("role", "radio");
    $("profils").append(b);
  }
}

// --- affichage de l'état ---------------------------------------------------
async function afficher(e) {
  if (e.langue !== langue) {
    langue = e.langue;
    T = await (await fetch("textes")).json();
    etat = e;
    traduire();
  }
  etat = e;
  themer();
  animer();
  const v = e.videos[e.courante], occupe = !!e.travail;
  texte("titre", v ? v.nom : "DVR Cleaner");
  texte("sous-titre", v ? `${e.videos.length > 1 ? `${t("principal.rang", { i: e.courante + 1, n: e.videos.length })} · ` : ""}${v.temps} · ${v.taille}` : t("app.accroche"));
  $("depot").hidden = !!v;
  texte("d-titre", t(e.depot ? "principal.depose" : "principal.choisis"));
  texte("d-aide", t(e.depot ? "principal.ou_clique" : "principal.clique"));
  $("ligne-temps").hidden = !v;
  $("coupe").hidden = !v || v.entiere;
  $("sortie").hidden = !v;
  texte("s-dossier", e.apparence.sortie ? "\u200e" + e.apparence.sortie : t("sortie.a_cote"));
  $("s-dossier").title = e.apparence.sortie;
  $("b-origine").hidden = !e.apparence.sortie;
  $("b-sortie").disabled = $("b-origine").disabled = occupe;
  bandeau(e, occupe);
  montrerApercu(e, v);
  if (v) {
    const t = $("temps");
    t.max = v.duree;
    if (!t.matches(":active") && !friser.prise) t.value = e.instant;
    t.disabled = $("p-debut").disabled = $("p-fin").disabled = $("b-tout").disabled = occupe;
    texte("horloge", `${horloge(t.value)} / ${v.temps}`);
    if (!friser.prise) friser(v.debut, v.fin);
    texte("c-note", v.note);
  }
  for (const [cle, poser] of Object.entries(champs)) if (cle in e.reglages) { if (!(cle in aEnvoyer)) poser(e.reglages[cle]); poser.e.disabled = occupe; }
  champs.fond.checked = e.apparence.fond;
  champs.langue.selectedIndex = e.langues.findIndex((l) => l[0] === e.apparence.langue);
  for (const b of $("profils").children) {
    const ici = b.dataset.id === e.profil;
    b.setAttribute("aria-checked", ici);
    b.tabIndex = ici || (!e.profil && b === $("profils").firstChild) ? 0 : -1;
    b.disabled = occupe;
  }
  pastille($("profils"));
  if (occupe) bulle();
  texte("info-ia", e.info_ia);
  texte("info-pc", e.pc.lignes.join("\n"));
  texte("b-analyse", t(e.premiere ? "pc.analyser" : "pc.refaire"));
  $("b-analyse").disabled = $("b-ajouter").disabled = occupe;
  pc(e.pc.choix, occupe);
  dock(e, occupe);
  accueil(e);
  const err = e.erreurs.join("\n\n");
  if (err !== erreurs) { erreurs = err; $("erreur").hidden = !err; $("erreur").firstChild.textContent = err; }
}

function dock(e, occupe) {
  const n = e.videos.length;
  let titre = "", detail = "";
  if (occupe) [titre, detail] = e.travail.arret ? [t("etat.arret"), ""] : [t("etat.nettoyage", { p: Math.round(100 * e.travail.part) }), e.travail.detail];
  else if (e.fin) [titre, detail] = [e.fin.titre, e.fin.detail];
  else if (n) {
    titre = t("etat.prete", { n });
    detail = [e.choisi || (e.profil ? "" : t("etat.personnalise")), e.environ].filter(Boolean).join(" · ");
  }
  texte("etat", titre);
  texte("detail", detail);
  const b = $("b-go");
  b.textContent = t(occupe ? "action.arreter" : e.fin?.voir ? "action.voir" : "action.nettoyer");
  b.classList.toggle("calme", occupe);
  b.disabled = !n || !!e.travail?.arret;
  $("barre").hidden = !occupe;
  if (occupe) $("barre").firstChild.style.width = `${100 * e.travail.part}%`;
}

function bandeau(e, occupe) {
  const cle = JSON.stringify([e.videos.map((v) => [v.nom, v.etat]), e.courante, occupe]);
  $("bandeau").hidden = e.videos.length < 2;
  if (bandeau.vu === cle) return;
  bandeau.vu = cle;
  $("bandeau").replaceChildren(...e.videos.map((v, i) => {
    const marque = { fait: "✓ ", erreur: "⚠ " }[v.etat] || "";
    const x = creer("button", { className: "croix", disabled: occupe, title: t("principal.retirer"), onclick: () => appel("retirer", i), innerHTML: '<svg viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></svg>' });
    x.setAttribute("aria-label", t("principal.retirer_nom", { nom: v.nom }));
    return creer("div", { className: "pilule" + (i === e.courante ? " ici" : "") }, creer("button", { textContent: marque + v.nom, onclick: () => appel("choisir", i) }), x);
  }));
  $("bandeau").children[e.courante]?.scrollIntoView({ block: "nearest", inline: "nearest" });
}

function pc(choix, occupe) {
  const cle = JSON.stringify([choix, occupe]);
  if (pc.vu === cle) return;
  pc.vu = cle;
  $("g-pc").replaceChildren();
  for (const c of choix) {
    const e = menu("g-pc", c.nom, c.options, (x) => appel("manuel", c.cle, x));
    e.selectedIndex = Math.max(0, c.options.findIndex((o) => o[1] === (c.valeur ?? null)));
    e.disabled = occupe;
  }
}

function accueil(e) {
  $("accueil").hidden = e.ecran === "principal";
  $("page").inert = e.ecran !== "principal";
  $("page").style.visibility = e.ecran === "principal" ? "" : "hidden";
  $("a-barre").hidden = $("a-etape").hidden = e.ecran !== "analyse";
  $("a-barre").firstChild.style.width = `${100 * e.etape.part}%`;
  texte("a-etape", e.etape.texte);
  if (e.ecran === ecran) return;
  ecran = e.ecran;
  if (ecran !== "principal") ouvrir(false);
  const [titre, phrase, boutons] = {
    principal: ["", "", []],
    analyse: [t(e.premiere ? "accueil.bienvenue" : "accueil.analyse"), t("accueil.phrase"), [[t("accueil.passer"), "passer"]]],
    pret: [t("accueil.pret"), `${e.pc.phrase}\n${t("accueil.pret_aide")}`, [[t("accueil.commencer"), "commencer", 1]]],
    change: [t("accueil.change"), t("accueil.change_phrase"), [[t("accueil.plus_tard"), "plus_tard"], [t("pc.refaire"), "analyser", 1]]],
  }[ecran];
  texte("a-titre", titre);
  texte("a-phrase", phrase);
  $("a-boutons").replaceChildren(...boutons.map(([t, a, fort]) => creer("button", { textContent: t, className: fort ? "principal" : "pilule simple", onclick: (ev) => { ev.target.disabled = true; appel(a); } })));
  $("a-boutons").lastChild?.focus({ focusVisible: false });
}

// --- aperçu avant / après --------------------------------------------------
const occupeApercu = (e) => e.travail ? "principal.apercu_apres" : "principal.preparation_apercu";
function montrerApercu(e, v) {
  const pret = v && e.apercu;
  $("vue").hidden = !v || (!pret && !(apercu && !e.message));
  $("attente").hidden = !v || !$("vue").hidden;
  texte("attente", e.message || t(occupeApercu(e)));
  if (!v) apercu = 0;
  if (!pret || e.apercu === apercu) return;
  apercu = e.apercu;
  // les deux images changent ensemble, sans clignoter
  const neuves = ["avant", "apres"].map((n) => Object.assign(new Image(), { src: `image/${n}?${apercu}` }));
  Promise.all(neuves.map((i) => i.decode())).then(() => {
    if (apercu !== e.apercu) return;
    $("avant").src = neuves[0].src;
    $("apres").src = neuves[1].src;
    cadrer(neuves[0].width / neuves[0].height);
  }).catch(() => { });
}
function cadrer(rapport = cadrer.rapport) {
  if (!rapport) return;
  cadrer.rapport = rapport;
  const v = $("vue"), marge = 14;   // liseré gris neutre, puis le fond animé
  const l = $("scene").clientWidth - 2 * marge, h = $("scene").clientHeight - 2 * marge;
  if (l < 1 || h < 1) return;
  const large = Math.min(l, h * rapport);
  v.style.setProperty("--l", `${large + 2 * marge}px`);
  v.style.setProperty("--h", `${large / rapport + 2 * marge}px`);
  v.style.setProperty("--cote", `${marge}px`);
  v.style.setProperty("--haut", `${marge}px`);
  cadrer.cote = marge; cadrer.large = large;
  couper(coupe);
}
function couper(p) {
  coupe = Math.min(100, Math.max(0, p));
  const x = cadrer.cote + cadrer.large * coupe / 100, v = $("vue");
  v.style.setProperty("--x", `${x}px`);
  v.setAttribute("aria-valuenow", Math.round(coupe));
  $("e-avant").classList.toggle("cachee", x < cadrer.cote + 100);
  $("e-apres").classList.toggle("cachee", x > cadrer.cote + cadrer.large - 100);
}
const glisser = (ev) => couper(100 * (ev.clientX - $("vue").getBoundingClientRect().left - cadrer.cote) / cadrer.large);
$("vue").onpointerdown = (ev) => { $("vue").setPointerCapture(ev.pointerId); glisser(ev); };
$("vue").onpointermove = (ev) => { if (ev.buttons) glisser(ev); };
$("vue").onkeydown = (ev) => { const s = { ArrowLeft: -4, ArrowRight: 4 }[ev.key]; if (s) { couper(coupe + s); ev.preventDefault(); } };
new ResizeObserver(() => cadrer()).observe($("scene"));

// --- partie gardée : deux poignées de part et d'autre du curseur -----------
function friser(debut, fin) {
  const d = etat.videos[etat.courante].duree, f = $("frise").style;
  f.setProperty("--d", debut / d);
  f.setProperty("--f", fin / d);
  for (const [id, x] of [["p-debut", debut], ["p-fin", fin]]) {
    $(id).setAttribute("aria-valuemax", d);
    $(id).setAttribute("aria-valuenow", x);
    $(id).setAttribute("aria-valuetext", horloge(x));
  }
}
function bouger(bord, s) {
  const v = etat.videos[etat.courante], mini = Math.min(1, v.duree);
  if (bord === "debut") v.debut = Math.min(Math.max(0, s), v.fin - mini);
  else v.fin = Math.max(Math.min(v.duree, s), v.debut + mini);
  friser(v.debut, v.fin);
  $("temps").value = v[bord];
  texte("horloge", `${horloge(v[bord])} / ${v.temps}`);
  clearTimeout(bouger.t);
  bouger.t = setTimeout(() => appel("couper", bord, v[bord]), 90);
}
for (const bord of ["debut", "fin"]) {
  const p = $(`p-${bord}`);
  p.onpointerdown = (ev) => {
    p.setPointerCapture(ev.pointerId);
    friser.prise = ev.clientX - (p.getBoundingClientRect()[bord === "debut" ? "right" : "left"]) || .01;
  };
  p.onpointermove = (ev) => {
    if (!friser.prise) return;
    const r = $("temps").getBoundingClientRect(), v = etat.videos[etat.courante];
    // le bord de la poignée touche celui du curseur : 10 px, son rayon, les séparent du temps visé
    const x = ev.clientX - friser.prise + (bord === "debut" ? 10 : -10);
    bouger(bord, Math.round(10 * v.duree * (x - r.left - 10) / (r.width - 20)) / 10);
  };
  p.onpointerup = p.onpointercancel = () => { friser.prise = 0; };
  p.onkeydown = (ev) => {
    const v = etat.videos[etat.courante], pas = ev.shiftKey ? 5 : .5;
    const s = { ArrowLeft: v[bord] - pas, ArrowDown: v[bord] - pas, ArrowRight: v[bord] + pas, ArrowUp: v[bord] + pas, PageDown: v[bord] - 10, PageUp: v[bord] + 10,
      Home: bord === "debut" ? 0 : v.debut, End: bord === "debut" ? v.fin : v.duree }[ev.key];
    if (s !== undefined) { bouger(bord, s); ev.preventDefault(); }
  };
}
$("b-sortie").onclick = () => appel("sortie");
$("b-origine").onclick = () => appel("sortie_origine");
$("b-tout").onclick = () => { appel("tout_garder"); $("temps").focus({ focusVisible: false }); };

// --- actions ---------------------------------------------------------------
function ouvrir(oui) {
  document.body.classList.toggle("ouvert", oui);
  $("tiroir").inert = !oui;
  $("b-reglages").setAttribute("aria-expanded", oui);
  if (oui) $("b-fermer").focus({ focusVisible: false });
  else if ($("tiroir").contains(document.activeElement)) $("b-reglages").focus();
}
$("b-reglages").onclick = () => ouvrir(!document.body.classList.contains("ouvert"));
$("b-fermer").onclick = () => ouvrir(false);
$("b-ajouter").onclick = $("depot").onclick = () => appel("parcourir");
$("b-analyse").onclick = () => appel("analyser");
$("b-go").onclick = () => appel(etat.travail ? "arreter" : etat.fin?.voir ? "voir" : "nettoyer");
$("erreur").lastElementChild.onclick = () => { $("erreur").hidden = true; };
$("temps").oninput = (ev) => { const v = etat.videos[etat.courante]; ev.target.value = Math.min(v.fin, Math.max(v.debut, ev.target.value)); texte("horloge", `${horloge(ev.target.value)} / ${etat.videos[etat.courante].temps}`); clearTimeout(ouvrir.t); ouvrir.t = setTimeout(() => appel("instant", +ev.target.value), 90); };
$("themes").onclick = (ev) => { const b = ev.target.closest("button"); if (b) appel("apparence", { theme: b.dataset.themeChoisi }); };
for (const groupe of [$("themes"), $("profils")]) groupe.onkeydown = (ev) => {
  const s = { ArrowLeft: -1, ArrowRight: 1 }[ev.key], b = [...groupe.children];
  const suivant = s && b[(b.indexOf(document.activeElement) + s + b.length) % b.length];
  if (suivant) { suivant.focus(); suivant.click(); }
};
addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") { bulle(); ouvrir(false); }
  if (ev.key === "Delete" && etat && ev.target.tagName !== "INPUT") appel("retirer", etat.courante);
  if (ev.ctrlKey && ev.key === "o") { ev.preventDefault(); appel("parcourir"); }
});
addEventListener("contextmenu", (ev) => ev.preventDefault());

// le chemin complet des fichiers déposés est lu par la fenêtre (Python), pas par la page
let survols = 0;
addEventListener("dragenter", () => document.body.classList.toggle("survole", ++survols > 0));
addEventListener("dragleave", () => document.body.classList.toggle("survole", --survols > 0));
addEventListener("dragover", (ev) => ev.preventDefault());
addEventListener("drop", (ev) => { ev.preventDefault(); survols = 0; document.body.classList.remove("survole"); if (etat && !etat.depot) appel("parcourir"); });
addEventListener("beforeunload", (ev) => { if (etat?.travail) ev.preventDefault(); });

// l'un après l'autre : un changement de langue attend le chargement des textes
let file = Promise.resolve();
new EventSource("evenements").onmessage = (m) => { file = file.then(() => afficher(JSON.parse(m.data))).catch(console.error); };
