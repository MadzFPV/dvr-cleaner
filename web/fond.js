// Fond animé : lignes de niveau d'un relief procédural qui ondule lentement.
// Il dessine aussi l'intérieur des panneaux de verre (flou, couleurs ravivées, bords déviés) : bien moins
// coûteux que backdrop-filter, car le flou se calcule sur une petite copie.
// Le canvas doit être dimensionné par le CSS (par exemple position:fixed; inset:0; width:100%; height:100%).

const BUDGET_PIXELS = 0.9e6;
const IPS_MAX = 24;
const PERIODE = 150;        // s : tout le mouvement est périodique, la boucle est donc invisible
const DEPART = 40;          // s : instant de la première image
const FONDU = 400;          // ms
const IPS_MINIMUM = 18;     // en dessous, le PC est jugé trop lent
const CHAUFFE = 1000, MESURE = 3000; // ms
const REESSAIS = 2, ATTENTE = 30000;  // un autre calcul a pu ralentir le PC : on remesure plus tard, puis on renonce

const UNITE = 520;          // pixels CSS par unité de relief
const NIVEAUX = 20;         // lignes par unité de hauteur
const DERIVE = 0.35;        // rayon du lent déplacement circulaire
const VERRES = 8;           // panneaux au plus
const MAILLE = 8;           // pixels CSS : le relief, très doux, est calculé sur cette grille puis interpolé

// Chaque teinte est en RVB 0..1 ; dosage = [ligne fine, ligne principale, halo]
const rvb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
const PALETTES = {
  sombre: {
    creux: rvb("#06040c"), relief: rvb("#130a22"), fine: rvb("#8a55dc"), principale: rvb("#ff4fe0"),
    halo: rvb("#d62bd8"), sommet: rvb("#45e6ff"), dosage: [0.85, 1.0, 0.55],
    eclat: [2.1, 1.55, 0],   // verre : saturation, luminosité
  },
  clair: {
    creux: rvb("#fbf9fe"), relief: rvb("#f1eafa"), fine: rvb("#9a76d0"), principale: rvb("#cf2fbe"),
    halo: rvb("#ee8fe4"), sommet: rvb("#1fa3c4"), dosage: [0.72, 0.95, 0.38],
    eclat: [2.4, 1.0, 0],
  },
};
const CLES = Object.keys(PALETTES.sombre);

const SOMMETS = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID % 2, gl_VertexID / 2) * 4.0 - 1.0, 0.0, 1.0); }`;

const HACHE = `
uint hache(ivec2 c) {
  uint h = uint(c.x) * 0x9E3779B1u ^ uint(c.y) * 0x85EBCA77u;
  h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 12; h *= 0x297A2D39u;
  return h ^ (h >> 15);
}`;

// Premier passage : le relief sur une petite grille. C'est lui qui coûte cher.
// La fonction relief() a son double en JavaScript plus bas (repli 2D) : modifier les deux ensemble.
const CHAMP = `#version 300 es
precision highp float;
precision highp int;
uniform vec2 grille;
uniform float phase;
out vec4 sortie;
${HACHE}// Pente au nœud : elle tourne d'un nombre entier de tours par période (1 ou 2, dans un sens ou l'autre).
float pente(ivec2 c, vec2 d) {
  uint h = hache(c);
  float tours = float(1u + (h >> 17 & 1u)) * ((h >> 16 & 1u) == 1u ? 1.0 : -1.0);
  float a = float(h & 0xFFFFu) * ${2 * Math.PI / 65536} + tours * phase;
  return dot(vec2(cos(a), sin(a)), d);
}
float bruit(vec2 p) {
  vec2 b = floor(p), f = p - b;
  ivec2 c = ivec2(b);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  return mix(mix(pente(c, f), pente(c + ivec2(1, 0), f - vec2(1, 0)), u.x),
             mix(pente(c + ivec2(0, 1), f - vec2(0, 1)), pente(c + ivec2(1, 1), f - vec2(1, 1)), u.x), u.y);
}
float relief(vec2 p) {
  p += ${DERIVE} * vec2(cos(phase), sin(phase));
  vec2 q = p + 0.75 * vec2(bruit(p * 0.7 + 17.3), bruit(p * 0.7 - 41.9));
  return bruit(q) + 0.42 * bruit(mat2(1.4, 1.1, -1.1, 1.4) * q + 7.7)
                  + 0.10 * bruit(mat2(1.9, -3.1, 3.1, 1.9) * q - 23.1);
}
void main() { sortie = vec4(relief((gl_FragCoord.xy - 0.5 * grille) * ${(MAILLE / UNITE).toFixed(8)})); }`;

// Second passage : les lignes, à pleine résolution.
const FRAGMENTS = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D champ, flou;
uniform vec4 verres[${VERRES}];   // centre et demi-taille, en pixels CSS depuis le centre
uniform float rayons[${VERRES}];
uniform int nombre;
uniform vec2 taille, grille;
uniform float echelle;
uniform vec3 creux, relief_, fine, principale, halo, sommet, dosage, eclat;
out vec4 sortie;
${HACHE}
// Interpolation bicubique en quatre lectures : les lignes restent lisses entre les mailles.
float lire(vec2 p) {
  vec2 i = floor(p - 0.5), f = p - 0.5 - i, r = 1.0 - f;
  vec2 a = r * r * r / 6.0, d = f * f * f / 6.0, b = 2.0 / 3.0 - f * f * (1.0 - 0.5 * f), c = 1.0 - a - b - d;
  vec2 g = a + b, h = c + d, x = (i - 0.5 + b / g) / grille, y = (i + 1.5 + d / h) / grille;
  return g.y * (g.x * texture(champ, x).r + h.x * texture(champ, vec2(y.x, x.y)).r)
       + h.y * (g.x * texture(champ, vec2(x.x, y.y)).r + h.x * texture(champ, y).r);
}
float trait(float d, float largeur) {
  float l = max(largeur, 1.1);  // jamais plus fin qu'un pixel : on baisse l'opacité à la place
  return (1.0 - smoothstep(l * 0.5 - 0.7, l * 0.5 + 0.7, d)) * largeur / l;
}
vec3 lignes(float h, float n, float g) {
  float gCss = g * echelle;
  float rang = round(n), rangP = round(n / 5.0) * 5.0;
  float d = abs(n - rang) / max(g, 1e-5), dP = abs(n - rangP) / max(g, 1e-5);

  // Sur un plat la ligne s'étalerait en tache ; trop serrées, les lignes moireraient.
  float net = smoothstep(0.0008, 0.005, gCss) * (1.0 - smoothstep(0.28, 0.5, g));
  float vie = mix(0.7, 1.0, smoothstep(-0.45, 0.25, h));
  float cime = smoothstep(0.22, 0.5, h);

  vec3 c = mix(creux, relief_, smoothstep(-0.5, 0.6, h));
  float lueur = exp(-dP / (echelle * 9.0)) * smoothstep(0.001, 0.014, gCss);
  c = mix(c, mix(halo, sommet, cime), lueur * dosage.z * vie);
  if (rang != rangP) c = mix(c, mix(fine, sommet, cime * 0.7), trait(d, 1.0 * echelle) * net * dosage.x * vie);
  c = mix(c, mix(principale, sommet, cime), trait(dP, 2.2 * echelle) * net * dosage.y * vie);
  return c;
}
// Distance au bord du panneau, négative dedans, et direction de ce bord.
vec3 bord(vec2 p, vec4 v, float r) {
  vec2 q = abs(p - v.xy) - v.zw + r, s = sign(p - v.xy);
  if (q.x > 0.0 && q.y > 0.0) return vec3(length(q) - r, s * normalize(q));
  return q.x > q.y ? vec3(q.x - r, s.x, 0.0) : vec3(q.y - r, 0.0, s.y);
}
void main() {
  vec2 p = (gl_FragCoord.xy - 0.5 * taille) / echelle;   // pixels CSS depuis le centre
  float h = lire(p / ${MAILLE}.0 + 0.5 * grille), n = h * ${NIVEAUX}.0;
  float g = length(vec2(dFdx(n), dFdy(n)));              // niveaux par pixel
  vec3 pres = vec3(1e4, 0.0, 0.0);
  for (int i = 0; i < nombre; i++) {
    vec3 b = bord(p, verres[i], rayons[i]);
    if (b.x < pres.x) pres = b;
  }
  float dedans = clamp(0.5 - pres.x * echelle, 0.0, 1.0);
  vec3 c = dedans < 1.0 ? lignes(h, n, g) : vec3(0.0);
  if (dedans > 0.0) {
    float f = pow(clamp(1.0 + pres.x / 30.0, 0.0, 1.0), 2.0);
    vec3 v = texture(flou, (p - 48.0 * f * pres.yz) * echelle / taille + 0.5).rgb;
    v = clamp(mix(vec3(dot(v, vec3(0.213, 0.715, 0.072))), v, eclat.x) * eclat.y, 0.0, 1.0);
    c = mix(c, v, dedans);
  }

  // Tramage d'un demi-niveau contre les bandes dans les aplats.
  c += (float(hache(ivec2(gl_FragCoord.xy)) & 255u) / 255.0 - 0.5) / 255.0;
  sortie = vec4(c, 1.0);
}`;

// Flou gaussien, une direction à la fois, sur une copie au quart.
const FLOU = `#version 300 es
precision highp float;
uniform sampler2D source;
uniform vec2 taille, pas;
out vec4 sortie;
void main() {
  vec2 p = gl_FragCoord.xy / taille;
  vec3 c = vec3(0.0); float somme = 0.0;
  for (int i = -15; i <= 15; i++) {
    float x = float(i), w = exp(-x * x / 78.0);    // écart type : 6,25 texels, soit 25 pixels CSS
    c += w * texture(source, p + x * pas / taille).rgb; somme += w;
  }
  sortie = vec4(c / somme, 1.0);
}`;

// ---------- Double JavaScript du relief, pour le repli 2D ----------
function pente(cx, cy, dx, dy, phase) {
  let h = Math.imul(cx, 0x9E3779B1) ^ Math.imul(cy, 0x85EBCA77);
  h ^= h >>> 15; h = Math.imul(h, 0x2C1B3C6D); h ^= h >>> 12; h = Math.imul(h, 0x297A2D39); h ^= h >>> 15;
  const tours = (1 + (h >>> 17 & 1)) * (h >>> 16 & 1 ? 1 : -1);
  const a = (h & 0xFFFF) * 2 * Math.PI / 65536 + tours * phase;
  return Math.cos(a) * dx + Math.sin(a) * dy;
}
function bruit(x, y, ph) {
  const cx = Math.floor(x), cy = Math.floor(y), fx = x - cx, fy = y - cy;
  const u = fx * fx * fx * (fx * (fx * 6 - 15) + 10), v = fy * fy * fy * (fy * (fy * 6 - 15) + 10);
  const bas = pente(cx, cy, fx, fy, ph) * (1 - u) + pente(cx + 1, cy, fx - 1, fy, ph) * u;
  const haut = pente(cx, cy + 1, fx, fy - 1, ph) * (1 - u) + pente(cx + 1, cy + 1, fx - 1, fy - 1, ph) * u;
  return bas * (1 - v) + haut * v;
}
function relief(x, y, ph) {
  x += DERIVE * Math.cos(ph); y += DERIVE * Math.sin(ph);
  const qx = x + 0.75 * bruit(x * 0.7 + 17.3, y * 0.7 + 17.3, ph);
  const qy = y + 0.75 * bruit(x * 0.7 - 41.9, y * 0.7 - 41.9, ph);
  return bruit(qx, qy, ph)
    + 0.42 * bruit(1.4 * qx - 1.1 * qy + 7.7, 1.1 * qx + 1.4 * qy + 7.7, ph)
    + 0.10 * bruit(1.9 * qx + 3.1 * qy - 23.1, -3.1 * qx + 1.9 * qy - 23.1, ph);
}

const lisse = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
const melange = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const css = (c, alpha) => `rgba(${c.map((v) => Math.round(v * 255)).join()},${alpha})`;

// Isolignes par « marching squares » : un Path2D par niveau, en pixels CSS.
function tracerIsolignes(l, h, phase) {
  const PAS = 8, nx = Math.ceil(l / PAS) + 1, ny = Math.ceil(h / PAS) + 1;
  const z = new Float32Array(nx * ny);
  for (let j = 0, k = 0; j < ny; j++)
    for (let i = 0; i < nx; i++, k++)
      z[k] = NIVEAUX * relief((i * PAS - l / 2) / UNITE, (h / 2 - j * PAS) / UNITE, phase);
  const chemins = new Map();
  for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
    const k = j * nx + i, x = i * PAS, y = j * PAS;
    const coins = [[x, y, z[k]], [x + PAS, y, z[k + 1]], [x + PAS, y + PAS, z[k + nx + 1]], [x, y + PAS, z[k + nx]]];
    const hauteurs = coins.map((c) => c[2]);
    for (let n = Math.ceil(Math.min(...hauteurs)); n <= Math.max(...hauteurs); n++) {
      const pts = [];
      coins.forEach((a, m) => {
        const b = coins[(m + 1) % 4];
        if ((a[2] < n) === (b[2] < n)) return;
        const t = (n - a[2]) / (b[2] - a[2]);
        pts.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
      });
      if (!chemins.has(n)) chemins.set(n, new Path2D());
      const p = chemins.get(n);
      for (let m = 0; m + 1 < pts.length; m += 2) { p.moveTo(...pts[m]); p.lineTo(...pts[m + 1]); }
    }
  }
  return chemins;
}

function peindre2d(ctx, chemins, echelle, pal) {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = css(melange(pal.creux, pal.relief, 0.45), 1);
  ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  ctx.scale(echelle, echelle);
  ctx.lineCap = "round";
  const tirer = (chemin, couleur, alpha, largeur) => {
    ctx.strokeStyle = css(couleur, alpha); ctx.lineWidth = largeur; ctx.stroke(chemin);
  };
  for (const [n, chemin] of chemins) {
    const h = n / NIVEAUX, vie = 0.7 + 0.3 * lisse(-0.45, 0.25, h), cime = lisse(0.22, 0.5, h);
    if (n % 5) { tirer(chemin, melange(pal.fine, pal.sommet, cime * 0.7), pal.dosage[0] * vie, 1); continue; }
    const halo = melange(pal.halo, pal.sommet, cime);
    for (const largeur of [22, 14, 8, 4]) tirer(chemin, halo, pal.dosage[2] * vie * 0.27, largeur);
    tirer(chemin, melange(pal.principale, pal.sommet, cime), pal.dosage[1] * vie, 2.2);
  }
}

function programme(gl, fragments, noms) {
  const prog = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, SOMMETS], [gl.FRAGMENT_SHADER, fragments]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, source); gl.compileShader(s); gl.attachShader(prog, s); gl.deleteShader(s);
  }
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    if (!gl.isContextLost()) console.warn("fond : shader refusé", gl.getProgramInfoLog(prog));
    return null;
  }
  const u = { prog };
  for (const nom of noms) u[nom] = gl.getUniformLocation(prog, nom === "relief" ? "relief_" : nom);
  return u;
}
function preparerGl(gl) {
  if (!gl.getExtension("EXT_color_buffer_float") && !gl.getExtension("EXT_color_buffer_half_float")) return null;
  const champ = programme(gl, CHAMP, ["grille", "phase"]);
  const lignes = champ && programme(gl, FRAGMENTS, ["champ", "flou", "taille", "grille", "echelle", "verres", "rayons", "nombre", ...CLES]);
  const flou = lignes && programme(gl, FLOU, ["source", "taille", "pas"]);
  if (!flou) return null;
  const cible = () => {
    const c = { image: gl.createTexture(), tampon: gl.createFramebuffer(), l: 0, h: 0 };
    gl.bindTexture(gl.TEXTURE_2D, c.image);
    for (const [k, v] of [["MIN_FILTER", "LINEAR"], ["MAG_FILTER", "LINEAR"], ["WRAP_S", "CLAMP_TO_EDGE"], ["WRAP_T", "CLAMP_TO_EDGE"]])
      gl.texParameteri(gl.TEXTURE_2D, gl[`TEXTURE_${k}`], gl[v]);
    return c;
  };
  return { champ, lignes, flou, relief: cible(), copie: cible(), biais: cible(), depoli: cible() };
}

function estLogiciel(gl) {
  const ext = gl.getExtension("WEBGL_debug_renderer_info");
  const nom = gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER);
  return /swiftshader|llvmpipe|softpipe|basic render|software/i.test(nom);
}

export function creerFond(canvas, { theme = "sombre", anime = true } = {}) {
  let gl = null, u = null, ctx = null, isolignes = null;
  let logiciel = false, lent = false, enPause = false, detruit = false, perdu = false;
  let clair = theme === "clair" ? 1 : 0, cible = clair;    // position dans le fondu entre palettes
  let verres = [];
  let temps = DEPART, dernier = 0, raf = 0, sale = true, secours = 0;
  let dureeMesure = 0, imagesMesure = 0, dates = [], reessais = 0, minuterie = 0;

  const tourne = () => !!u && anime && !enPause && !lent && !logiciel;

  function ouvrirGl() {
    u = preparerGl(gl);
    if (u) logiciel = estLogiciel(gl);
    else if (!gl.isContextLost()) passerEn2d();
  }
  function passerEn2d() {
    if (gl) {
      // Un canvas déjà pris par WebGL ne peut plus servir en 2D : on le remplace par son jumeau.
      const jumeau = canvas.cloneNode();
      observateur.disconnect(); ecouter(false);
      canvas.replaceWith(jumeau);
      canvas = jumeau; gl = u = null; perdu = false;
      observateur.observe(canvas);
    }
    ctx = canvas.getContext("2d", { alpha: false });
    sale = true;
  }

  function dessiner() {
    const l = canvas.clientWidth, h = canvas.clientHeight;
    if (!l || !h || perdu) return;
    const echelle = Math.min(devicePixelRatio || 1, Math.sqrt(BUDGET_PIXELS / (l * h)));
    const L = Math.max(1, Math.round(l * echelle)), H = Math.max(1, Math.round(h * echelle));
    if (canvas.width !== L || canvas.height !== H) { canvas.width = L; canvas.height = H; isolignes = null; }
    const phase = (temps % PERIODE) / PERIODE * 2 * Math.PI, f = lisse(0, 1, clair);
    const pal = {};
    for (const c of CLES) pal[c] = melange(PALETTES.sombre[c], PALETTES.clair[c], f);
    if (ctx) {
      isolignes ??= tracerIsolignes(l, h, phase);
      peindre2d(ctx, isolignes, echelle, pal);
    } else {
      const gx = Math.ceil(l / MAILLE) + 4, gy = Math.ceil(h / MAILLE) + 4;
      const lire = (unite, c) => { gl.activeTexture(gl.TEXTURE0 + unite); gl.bindTexture(gl.TEXTURE_2D, c.image); };
      const passe = (p, c, x, y) => {
        gl.bindFramebuffer(gl.FRAMEBUFFER, c?.tampon ?? null);
        if (c && (c.l !== x || c.h !== y)) {
          gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, c.image);
          const seul = c === u.relief;
          gl.texImage2D(gl.TEXTURE_2D, 0, seul ? gl.R16F : gl.RGBA16F, x, y, 0, seul ? gl.RED : gl.RGBA, gl.HALF_FLOAT, null);
          gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, c.image, 0);
          c.l = x; c.h = y;
        }
        gl.useProgram(p.prog); gl.viewport(0, 0, x, y);
      };
      const tracer = () => gl.drawArrays(gl.TRIANGLES, 0, 3);
      passe(u.champ, u.relief, gx, gy);
      gl.uniform2f(u.champ.grille, gx, gy); gl.uniform1f(u.champ.phase, phase);
      tracer();
      const lignes = (c, x, y, e, n) => {
        passe(u.lignes, c, x, y);
        lire(0, u.relief); lire(1, u.depoli);
        gl.uniform1i(u.lignes.champ, 0); gl.uniform1i(u.lignes.flou, 1); gl.uniform1i(u.lignes.nombre, n);
        gl.uniform2f(u.lignes.taille, x, y); gl.uniform2f(u.lignes.grille, gx, gy); gl.uniform1f(u.lignes.echelle, e);
        for (const c of CLES) gl.uniform3fv(u.lignes[c], pal[c]);
        tracer();
      };
      if (verres.length) {
        const x = Math.ceil(l / 4), y = Math.ceil(h / 4);
        lignes(u.copie, x * 2, y * 2, x * 2 / l, 0);
        for (const [de, vers, dx, dy] of [[u.copie, u.biais, 1, 0], [u.biais, u.depoli, 0, 1]]) {
          passe(u.flou, vers, x, y);
          lire(0, de); gl.uniform1i(u.flou.source, 0); gl.uniform2f(u.flou.taille, x, y); gl.uniform2f(u.flou.pas, dx, dy);
          tracer();
        }
        gl.useProgram(u.lignes.prog);
        gl.uniform4fv(u.lignes.verres, verres.flatMap((v) => [v.x + v.l / 2 - l / 2, h / 2 - v.y - v.h / 2, v.l / 2, v.h / 2]));
        gl.uniform1fv(u.lignes.rayons, verres.map((v) => Math.min(v.rayon, v.l / 2, v.h / 2)));
      }
      lignes(null, L, H, echelle, verres.length);
    }
    sale = false;
  }

  function demander() {
    if (raf || detruit || perdu || document.hidden) return;
    if (!canvas.clientWidth || !canvas.clientHeight) { dernier = 0; return; }  // masqué par le CSS : l'observateur réveillera
    if (sale || clair !== cible || tourne()) raf = requestAnimationFrame(image);
    else dernier = 0;   // au réveil, le temps repart d'où il s'est arrêté
  }
  function image(t) {
    raf = 0;
    if (!sale && dernier && t - dernier < 1000 / IPS_MAX - 2) return demander();
    const ecart = dernier ? t - dernier : 0, dt = Math.min(ecart, 100);
    dernier = t;
    if (tourne()) {
      temps = (temps + dt / 1000) % PERIODE;
      dates.push(t);
      while (dates[0] < t - 1000) dates.shift();
      if (dureeMesure < CHAUFFE + MESURE) {
        dureeMesure += ecart;
        if (dureeMesure > CHAUFFE) imagesMesure++;
        if (dureeMesure >= CHAUFFE + MESURE && imagesMesure * 1000 / (dureeMesure - CHAUFFE) < IPS_MINIMUM) {
          lent = true;
          if (reessais++ < REESSAIS) minuterie = setTimeout(() => { remesurer(); demander(); }, ATTENTE);
        }
      }
    }
    const pas = dt / FONDU;
    clair = cible > clair ? Math.min(cible, clair + pas) : Math.max(cible, clair - pas);
    dessiner();
    demander();
  }
  function remesurer() { clearTimeout(minuterie); lent = false; dureeMesure = imagesMesure = 0; }
  function figer() { cancelAnimationFrame(raf); raf = 0; dernier = 0; dates = []; }

  const surVisibilite = () => { figer(); sale = true; demander(); };
  const surPerte = (e) => {
    e.preventDefault();       // sans quoi le navigateur ne restaure jamais le contexte
    perdu = true; u = null; figer();
    secours = setTimeout(() => { passerEn2d(); demander(); }, 4000);
  };
  const surRetour = () => { clearTimeout(secours); perdu = false; ouvrirGl(); sale = true; demander(); };
  function ecouter(oui) {
    const m = oui ? "addEventListener" : "removeEventListener";
    canvas[m]("webglcontextlost", surPerte);
    canvas[m]("webglcontextrestored", surRetour);
  }
  const observateur = new ResizeObserver(() => { sale = true; demander(); });

  ecouter(true);
  gl = canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, powerPreference: "low-power" });
  if (gl) ouvrirGl(); else passerEn2d();
  observateur.observe(canvas);
  document.addEventListener("visibilitychange", surVisibilite);
  demander();

  return {
    theme(t) { cible = t === "clair" ? 1 : 0; demander(); },
    // Panneaux à dépolir : [{ x, y, l, h, rayon }] en pixels CSS. Faux si ce mode ne sait pas le faire.
    verres(liste) { verres = liste.slice(0, VERRES); sale = true; demander(); return !ctx; },
    pause() { enPause = true; if (!sale && clair === cible) figer(); },
    reprendre() { enPause = false; demander(); },
    anime(oui) {
      if (anime === !!oui) return;   // appel répété par l'interface : ne pas relancer la mesure
      anime = !!oui;
      if (anime) { reessais = 0; remesurer(); }
      demander();
    },
    detruire() {
      detruit = true; figer(); clearTimeout(secours); clearTimeout(minuterie);
      observateur.disconnect(); ecouter(false);
      document.removeEventListener("visibilitychange", surVisibilite);
      gl?.getExtension("WEBGL_lose_context")?.loseContext();
    },
    etat() {
      const mode = ctx ? "2d" : !anime || lent || logiciel ? "fixe" : enPause || document.hidden ? "pause" : "anime";
      return { mode, ips: mode === "anime" ? Math.max(0, dates.length - 1) : 0, largeur: canvas.width, hauteur: canvas.height };
    },
    // Interne (essais, vidéo) : image immédiate à un instant et à un mélange sombre→clair imposés.
    _dessiner(secondes, part = clair) { temps = secondes; clair = cible = part; isolignes = null; dessiner(); },
  };
}
