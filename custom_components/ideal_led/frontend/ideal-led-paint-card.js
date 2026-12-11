/*
 * iDeal LED paint card: paint the LEDs of a light one by one,
 * like the painting page of the vendor app.
 *
 *   type: custom:ideal-led-paint-card
 *   entity: light.my_lamp     # required, an iDeal LED light
 *   title: My lamp            # optional, defaults to the light's name
 *   columns: 10               # optional, LEDs per row; default: fit about half the screen height
 *   serpentine: true          # optional, every other row right to left, as the app draws
 *   mirror: false             # optional, matrix lights only: draw the grid left to right reversed
 *   show_numbers: false       # optional, LED numbers on the grid
 *   language: pl              # optional, en, de, es, fr, pl or pt; default: the Home Assistant language
 *
 * Matrix lights: when the integration sends a grid (columns, rows,
 * column_major, mirror), the card draws the LEDs where they sit on the
 * matrix. The columns and serpentine options are then ignored; mirror, if
 * set, overrides the integration's mirror. For strips and curtains (no grid)
 * columns and serpentine apply as usual, and mirror is ignored.
 *
 * The integration serves and loads this file. It keeps the picture (the lamp
 * cannot report it) and sends it to the light.
 *
 * The Effects tab is the alternative to the picture: the light's own effect
 * list (the effect_list attribute, as in the more-info dialog), played with
 * light.turn_on, and the effect speed number entity of the same device.
 * Painting, or "Show the picture", brings the picture back.
 *
 * The Pattern tab shows the picture as a pattern string (made by the
 * integration), copies it, and applies a pasted one. The same string works
 * in the ideal_led.set_paint_pattern action.
 */

const CARD_TYPE = "ideal-led-paint-card";
const DOMAIN = "ideal_led";
const WS_SUBSCRIBE = "ideal_led/paint/subscribe";
const WS_UPDATE = "ideal_led/paint/update";
const SEND_DELAY_MS = 80;
const MIN_AUTO_COLUMNS = 10;  // the vendor app draws 10 per row
const GRID_SCREEN_SHARE = 0.55;  // automatic columns keep the grid within this share of the screen height
const DEFAULT_MOTION = { name: "still", reverse: false, density: 80, speed: 100 };

const PRESETS = [
  [0, 100, 100], [30, 100, 100], [60, 100, 100], [120, 100, 100], [180, 100, 100],
  [240, 100, 100], [270, 100, 100], [300, 100, 100], [0, 0, 100],
];

const STRINGS = {
  en: {
    brush: "Brush", eraser: "Eraser", picker: "Picker", fill: "Fill", clear: "Clear",
    send_all: "Send all", hue: "Hue", saturation: "Saturation", brightness: "Brightness",
    presets: "Colours", used: "In the picture", lit: "{lit} of {count} LEDs lit",
    sending: "Sending…", send_failed: "Not sent: {error}", no_entity: "Set an entity in the card options.",
    not_found: "{entity} is not an iDeal LED light.",
    not_ready: "Home Assistant has not set up the light yet, because it has not seen it over Bluetooth. The light takes one connection at a time: close other apps that are connected to it. The card retries by itself.",
    not_supported: "This light cannot paint single LEDs.",
    waiting: "Waiting for the LED count from the light…", unavailable: "The light is unavailable.",
    confirm_clear: "Turn every LED off?",
    help: "Click or drag to paint. Clicking an LED that already has the brush colour turns it off. Right mouse button: eraser.",
    colour: "Colour", motion: "Motion", direction: "Direction", density: "Density", speed: "Speed", shift: "Shift picture",
    effects: "Effects", effect: "Effect", choose_effect: "Choose an effect…", show_picture: "Show the picture",
    effect_on: "Effect: {effect}", no_effects: "This light has no effects.",
    effects_help: "The lamp plays an effect instead of the picture. Painting or Show the picture brings the picture back.",
    pattern: "Pattern", pattern_current: "This picture as a pattern", copy_pattern: "Copy pattern", copied: "Copied",
    copy_failed: "Could not copy: select the text and copy it by hand.", pattern_paste: "Paste a pattern", apply_pattern: "Apply",
    pattern_help: "One colour per LED from LED 1, such as #FF0000*15, #0000FF*45. off or - turns an LED off. Apply replaces the whole picture.", automation: "For an automation", copy_automation: "Copy automation",
    motion_tool: "Pixel effect", legend: "Pixel effect: click a lit LED to change its motion. Marks:", moving_count: "{moving} moving",
    motions: {
      still: "No motion", breathe: "Breathe", flash: "Flash", blink: "Blink",
      move_left: "Move left", move_right: "Move right", move_up: "Move up", move_down: "Move down",
    },
  },
  pl: {
    brush: "Pędzel", eraser: "Gumka", picker: "Pipeta", fill: "Wypełnij", clear: "Wyczyść",
    send_all: "Wyślij całość", hue: "Barwa", saturation: "Nasycenie", brightness: "Jasność",
    presets: "Kolory", used: "W rysunku", lit: "Świeci {lit} z {count} diod",
    sending: "Wysyłanie…", send_failed: "Nie wysłano: {error}", no_entity: "Wybierz encję w opcjach karty.",
    not_found: "{entity} nie jest lampą iDeal LED.",
    not_ready: "Home Assistant jeszcze nie uruchomił lampy, bo nie widzi jej przez Bluetooth. Lampa przyjmuje jedno połączenie naraz: zamknij inne aplikacje połączone z lampą. Karta spróbuje ponownie sama.",
    not_supported: "Ta lampa nie umie malować pojedynczych diod.",
    waiting: "Czekam na liczbę diod z lampy…", unavailable: "Lampa jest niedostępna.",
    confirm_clear: "Zgasić wszystkie diody?",
    help: "Kliknij lub przeciągnij, aby malować. Kliknięcie diody w kolorze pędzla gasi ją. Prawy przycisk myszy: gumka.",
    colour: "Kolor", motion: "Ruch", direction: "Kierunek", density: "Gęstość", speed: "Prędkość", shift: "Przesuń rysunek",
    effects: "Efekty", effect: "Efekt", choose_effect: "Wybierz efekt…", show_picture: "Pokaż rysunek",
    effect_on: "Efekt: {effect}", no_effects: "Ta lampa nie ma efektów.",
    effects_help: "Lampa gra efekt zamiast rysunku. Malowanie albo Pokaż rysunek przywraca rysunek.",
    pattern: "Wzór", pattern_current: "Ten rysunek jako wzór", copy_pattern: "Kopiuj wzór", copied: "Skopiowano",
    copy_failed: "Nie udało się skopiować: zaznacz tekst i skopiuj go ręcznie.", pattern_paste: "Wklej wzór", apply_pattern: "Zastosuj",
    pattern_help: "Jeden kolor na diodę od diody 1, np. #FF0000*15, #0000FF*45. off lub - gasi diodę. Zastosuj zastępuje cały rysunek.", automation: "Do automatyzacji", copy_automation: "Kopiuj automatyzację",
    motion_tool: "Efekt piksela", legend: "Efekt piksela: kliknij świecącą diodę, aby zmienić jej ruch. Oznaczenia:", moving_count: "{moving} w ruchu",
    motions: {
      still: "Bez ruchu", breathe: "Oddychanie", flash: "Błysk", blink: "Mruganie",
      move_left: "W lewo", move_right: "W prawo", move_up: "W górę", move_down: "W dół",
    },
  },
  de: {
    brush: "Pinsel", eraser: "Radierer", picker: "Pipette", fill: "Füllen", clear: "Leeren",
    send_all: "Alles senden", hue: "Farbton", saturation: "Sättigung", brightness: "Helligkeit",
    presets: "Farben", used: "Im Bild", lit: "{lit} von {count} LEDs leuchten",
    sending: "Wird gesendet…", send_failed: "Nicht gesendet: {error}", no_entity: "In den Kartenoptionen eine Entität festlegen.",
    not_found: "{entity} ist keine iDeal-LED-Leuchte.",
    not_ready: "Home Assistant hat die Leuchte noch nicht eingerichtet, weil es sie noch nicht über Bluetooth gesehen hat. Die Leuchte nimmt nur eine Verbindung gleichzeitig an: Andere Apps schließen, die mit der Leuchte verbunden sind. Die Karte versucht es selbst erneut.",
    not_supported: "Diese Leuchte kann keine einzelnen LEDs einfärben.",
    waiting: "Warte auf die LED-Anzahl der Leuchte…", unavailable: "Die Leuchte ist nicht verfügbar.",
    confirm_clear: "Alle LEDs ausschalten?",
    help: "Zum Malen klicken oder ziehen. Klicken auf eine LED, die schon die Pinselfarbe hat, schaltet die LED aus. Rechte Maustaste: Radierer.",
    colour: "Farbe", motion: "Bewegung", direction: "Richtung", density: "Dichte", speed: "Geschwindigkeit", shift: "Bild verschieben",
    effects: "Effekte", effect: "Effekt", choose_effect: "Effekt wählen…", show_picture: "Bild anzeigen",
    effect_on: "Effekt: {effect}", no_effects: "Diese Leuchte hat keine Effekte.",
    effects_help: "Die Leuchte spielt einen Effekt statt des Bilds. Malen oder Bild anzeigen holt das Bild zurück.",
    pattern: "Muster", pattern_current: "Dieses Bild als Muster", copy_pattern: "Muster kopieren", copied: "Kopiert",
    copy_failed: "Kopieren fehlgeschlagen: Den Text markieren und von Hand kopieren.", pattern_paste: "Muster einfügen", apply_pattern: "Anwenden",
    pattern_help: "Eine Farbe pro LED ab LED 1, etwa #FF0000*15, #0000FF*45. off oder - schaltet eine LED aus. Anwenden ersetzt das ganze Bild.", automation: "Für eine Automatisierung", copy_automation: "Automatisierung kopieren",
    motion_tool: "Pixel-Effekt", legend: "Pixel-Effekt: Auf eine leuchtende LED klicken, um ihre Bewegung zu ändern. Zeichen:", moving_count: "{moving} in Bewegung",
    motions: {
      still: "Keine Bewegung", breathe: "Atmen", flash: "Blitzen", blink: "Blinken",
      move_left: "Nach links", move_right: "Nach rechts", move_up: "Nach oben", move_down: "Nach unten",
    },
  },
  es: {
    brush: "Pincel", eraser: "Borrador", picker: "Cuentagotas", fill: "Rellenar", clear: "Limpiar",
    send_all: "Enviar todo", hue: "Tono", saturation: "Saturación", brightness: "Brillo",
    presets: "Colores", used: "En el dibujo", lit: "{lit} de {count} LEDs encendidos",
    sending: "Enviando…", send_failed: "No enviado: {error}", no_entity: "Elige una entidad en las opciones de la tarjeta.",
    not_found: "{entity} no es una luz iDeal LED.",
    not_ready: "Home Assistant aún no ha configurado la luz porque todavía no la ha visto por Bluetooth. La luz acepta una sola conexión a la vez: cierra otras apps conectadas a la luz. La tarjeta vuelve a intentarlo sola.",
    not_supported: "Esta luz no puede pintar LEDs sueltos.",
    waiting: "Esperando el número de LEDs de la luz…", unavailable: "La luz no está disponible.",
    confirm_clear: "¿Apagar todos los LEDs?",
    help: "Haz clic o arrastra para pintar. Hacer clic en un LED que ya tiene el color del pincel lo apaga. Botón derecho del ratón: borrador.",
    colour: "Color", motion: "Movimiento", direction: "Dirección", density: "Densidad", speed: "Velocidad", shift: "Desplazar dibujo",
    effects: "Efectos", effect: "Efecto", choose_effect: "Elige un efecto…", show_picture: "Mostrar el dibujo",
    effect_on: "Efecto: {effect}", no_effects: "Esta luz no tiene efectos.",
    effects_help: "La luz reproduce un efecto en lugar del dibujo. Pintar o Mostrar el dibujo recupera el dibujo.",
    pattern: "Patrón", pattern_current: "Este dibujo como patrón", copy_pattern: "Copiar patrón", copied: "Copiado",
    copy_failed: "No se pudo copiar: selecciona el texto y cópialo a mano.", pattern_paste: "Pega un patrón", apply_pattern: "Aplicar",
    pattern_help: "Un color por LED desde el LED 1, por ejemplo #FF0000*15, #0000FF*45. off o - apaga un LED. Aplicar reemplaza todo el dibujo.", automation: "Para una automatización", copy_automation: "Copiar automatización",
    motion_tool: "Efecto de píxel", legend: "Efecto de píxel: haz clic en un LED encendido para cambiar su movimiento. Marcas:", moving_count: "{moving} en movimiento",
    motions: {
      still: "Sin movimiento", breathe: "Respiración", flash: "Destello", blink: "Parpadeo",
      move_left: "Hacia la izquierda", move_right: "Hacia la derecha", move_up: "Hacia arriba", move_down: "Hacia abajo",
    },
  },
  fr: {
    brush: "Pinceau", eraser: "Gomme", picker: "Pipette", fill: "Remplir", clear: "Tout effacer",
    send_all: "Tout envoyer", hue: "Teinte", saturation: "Saturation", brightness: "Luminosité",
    presets: "Couleurs", used: "Dans le dessin", lit: "{lit} LEDs allumées sur {count}",
    sending: "Envoi…", send_failed: "Non envoyé : {error}", no_entity: "Choisissez une entité dans les options de la carte.",
    not_found: "{entity} n'est pas une lumière iDeal LED.",
    not_ready: "Home Assistant n'a pas encore configuré la lumière, car il ne l'a pas encore vue en Bluetooth. La lumière n'accepte qu'une connexion à la fois : fermez les autres applis connectées à la lumière. La carte réessaie d'elle-même.",
    not_supported: "Cette lumière ne peut pas peindre les LEDs une à une.",
    waiting: "En attente du nombre de LEDs de la lumière…", unavailable: "La lumière est indisponible.",
    confirm_clear: "Éteindre toutes les LEDs ?",
    help: "Cliquez ou glissez pour peindre. Cliquer sur une LED qui a déjà la couleur du pinceau l'éteint. Bouton droit de la souris : gomme.",
    colour: "Couleur", motion: "Mouvement", direction: "Sens", density: "Densité", speed: "Vitesse", shift: "Décaler le dessin",
    effects: "Effets", effect: "Effet", choose_effect: "Choisir un effet…", show_picture: "Afficher le dessin",
    effect_on: "Effet : {effect}", no_effects: "Cette lumière n'a pas d'effets.",
    effects_help: "La lumière joue un effet à la place du dessin. Peindre ou Afficher le dessin fait revenir le dessin.",
    pattern: "Motif", pattern_current: "Ce dessin sous forme de motif", copy_pattern: "Copier le motif", copied: "Copié",
    copy_failed: "Copie impossible : sélectionnez le texte et copiez-le à la main.", pattern_paste: "Collez un motif", apply_pattern: "Appliquer",
    pattern_help: "Une couleur par LED à partir de la LED 1, par exemple #FF0000*15, #0000FF*45. off ou - éteint une LED. Appliquer remplace tout le dessin.", automation: "Pour une automatisation", copy_automation: "Copier l'automatisation",
    motion_tool: "Effet de pixel", legend: "Effet de pixel : cliquez sur une LED allumée pour changer son mouvement. Repères :", moving_count: "{moving} en mouvement",
    motions: {
      still: "Aucun mouvement", breathe: "Respiration", flash: "Flash", blink: "Clignotement",
      move_left: "Vers la gauche", move_right: "Vers la droite", move_up: "Vers le haut", move_down: "Vers le bas",
    },
  },
  pt: {
    brush: "Pincel", eraser: "Borracha", picker: "Conta-gotas", fill: "Preencher", clear: "Limpar",
    send_all: "Enviar tudo", hue: "Tonalidade", saturation: "Saturação", brightness: "Brilho",
    presets: "Cores", used: "No desenho", lit: "{lit} de {count} LEDs acesos",
    sending: "A enviar…", send_failed: "Não enviado: {error}", no_entity: "Defina uma entidade nas opções do cartão.",
    not_found: "{entity} não é uma luz iDeal LED.",
    not_ready: "O Home Assistant ainda não configurou a luz, porque ainda não a viu por Bluetooth. A luz aceita uma ligação de cada vez: feche outras apps ligadas à luz. O cartão volta a tentar sozinho.",
    not_supported: "Esta luz não consegue pintar LEDs individuais.",
    waiting: "A aguardar o número de LEDs da luz…", unavailable: "A luz está indisponível.",
    confirm_clear: "Desligar todos os LEDs?",
    help: "Clique ou arraste para pintar. Clicar num LED que já tem a cor do pincel desliga o LED. Botão direito do rato: borracha.",
    colour: "Cor", motion: "Movimento", direction: "Sentido", density: "Densidade", speed: "Velocidade", shift: "Deslocar desenho",
    effects: "Efeitos", effect: "Efeito", choose_effect: "Escolha um efeito…", show_picture: "Mostrar o desenho",
    effect_on: "Efeito: {effect}", no_effects: "Esta luz não tem efeitos.",
    effects_help: "A luz reproduz um efeito em vez do desenho. Pintar ou Mostrar o desenho repõe o desenho.",
    pattern: "Padrão", pattern_current: "Este desenho como padrão", copy_pattern: "Copiar padrão", copied: "Copiado",
    copy_failed: "Não foi possível copiar: selecione o texto e copie-o à mão.", pattern_paste: "Cole um padrão", apply_pattern: "Aplicar",
    pattern_help: "Uma cor por LED a partir do LED 1, por exemplo #FF0000*15, #0000FF*45. off ou - desliga um LED. Aplicar substitui todo o desenho.", automation: "Para uma automação", copy_automation: "Copiar automação",
    motion_tool: "Efeito de píxel", legend: "Efeito de píxel: clique num LED aceso para mudar o movimento do LED. Marcas:", moving_count: "{moving} em movimento",
    motions: {
      still: "Sem movimento", breathe: "Respiração", flash: "Flash", blink: "Piscar",
      move_left: "Para a esquerda", move_right: "Para a direita", move_up: "Para cima", move_down: "Para baixo",
    },
  },
};

function hsvToRgb(h, s, v) {
  s /= 100; v /= 100;
  const f = (n) => {
    const k = (n + h / 60) % 6;
    return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))));
  };
  return [f(5), f(3), f(1)];
}

function css(colour) {
  const [r, g, b] = hsvToRgb(...colour);
  return `rgb(${r}, ${g}, ${b})`;
}

const sameColour = (a, b) => !!a && !!b && a[0] === b[0] && a[1] === b[1] && a[2] === b[2];

// Per-LED motion marks, drawn as a small badge on the LED (canvas) and in the
// legend (SVG). Coordinates are in units of the badge radius, centre 0,0.
const BREATHE_WAVE = "M-0.6 0 Q-0.3 -0.7 0 0 Q0.3 0.7 0.6 0";
const FLASH_BOLT = [[0.15, -0.7], [-0.4, 0.1], [-0.02, 0.1], [-0.15, 0.7], [0.4, -0.1], [0.02, -0.1]];
const MARKED_MOTIONS = ["breathe", "flash"];

function markSvg(motion) {
  let glyph;
  if (motion === "breathe") {
    glyph = `<path d="${BREATHE_WAVE}" fill="none" stroke="#fff" stroke-width="0.24" stroke-linecap="round"/>`;
  } else if (motion === "flash") {
    glyph = `<path d="M${FLASH_BOLT.map((p) => p.join(" ")).join(" L")} Z" fill="#fff"/>`;
  } else {
    glyph = `<circle r="0.3" fill="#fff"/>`;
  }
  return `<svg class="mark" viewBox="-1.1 -1.1 2.2 2.2" aria-hidden="true">`
    + `<circle r="0.95" fill="rgba(0,0,0,0.8)" stroke="#fff" stroke-width="0.12"/>${glyph}</svg>`;
}

class IdealLedPaintCard extends HTMLElement {
  constructor() {
    super();
    // Picture from the integration: led -> [h, s, v, motion]. Lights without
    // per-LED motion: the motion is always "still" and is never sent.
    this._pixels = new Map();
    // Changes not sent yet: led -> [h, s, v] (keeps the LED's motion),
    // [h, s, v, motion] (sets the motion) or null (off, drops the motion).
    this._pending = new Map();
    this._inflight = new Map(); // changes being sent, as _pending
    this._perLed = false;       // the light has a motion per LED
    this._ledCount = 0;
    this._supported = true;
    this._brush = [0, 100, 100];
    this._motion = { ...DEFAULT_MOTION };
    this._motions = ["still"];
    this._directional = [];
    this._usesDensity = false;
    this._grid = null;  // matrix lights: {columns, rows, column_major, mirror} from the integration
    this._pattern = null;  // the picture as a pattern string, from the integration
    this._motionSending = 0;
    this._tab = "colour";
    this._tool = "brush";
    this._error = "";
    this._loadError = "";
    this._drag = null;
    this._timer = null;
    this._unsub = null;
    this._subscribedTo = null;
    this._subRequest = 0;
    this.attachShadow({ mode: "open" });
  }

  // ----- Lovelace API -----

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid configuration");
    this._config = { ...config };
    if (this._root) this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    const oldState = this._hass && this._config && this._hass.states[this._config.entity];
    this._hass = hass;
    if (!this._root) this._build();
    if (this._config && this._config.entity !== this._subscribedTo) this._subscribe();
    else if (this._loadErrorCode === "not_ready" && this._config && hass.states[this._config.entity] !== oldState) {
      // The light may have been set up since: try again when its state changes.
      this._subscribe();
    }
    if (first) this._render();
    else {
      this._updateHeader();
      this._renderEffects();
    }
  }

  getCardSize() {
    const rows = this._rows();
    return 4 + Math.ceil(rows / 2);
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { domain: "light", integration: DOMAIN } } },
        { name: "title", selector: { text: {} } },
        { name: "columns", selector: { number: { min: 1, max: 100, mode: "box" } } },
        { name: "serpentine", selector: { boolean: {} } },
        { name: "mirror", selector: { boolean: {} } },
        { name: "show_numbers", selector: { boolean: {} } },
        { name: "language", selector: { select: { options: ["en", "de", "es", "fr", "pl", "pt"] } } },
      ],
      computeLabel: (schema) => ({
        columns: "LEDs per row (strips only)", serpentine: "Every other row right to left (strips only)",
        mirror: "Mirror the matrix left to right (matrix lights only)", show_numbers: "Show LED numbers",
        language: "Card language (empty: Home Assistant's)",
      })[schema.name],
    };
  }

  static getStubConfig(hass) {
    // A light of this integration, from the entity registry the frontend holds.
    const entries = Object.values(hass.entities || {});
    const found = entries.find((e) => e.platform === DOMAIN && e.entity_id.startsWith("light.")
      && hass.states[e.entity_id]);
    const entity = found && found.entity_id;
    return { entity: entity || "" };
  }

  connectedCallback() {
    // _subscribedTo is set from the start of _subscribe(), so a subscription
    // still on its way is not started a second time.
    if (this._hass && this._config && !this._subscribedTo) this._subscribe();
    if (this._canvas && !this._resize) {
      this._resize = new ResizeObserver(() => this._draw());
      this._resize.observe(this._canvas);
    }
  }

  disconnectedCallback() {
    this._unsubscribe();
    if (this._resize) { this._resize.disconnect(); this._resize = null; }
  }

  // ----- websocket -----

  async _subscribe() {
    this._unsubscribe();
    // Changed by every later _subscribe() and _unsubscribe(): an answer that
    // comes after one of them is dropped, so no subscription is left open.
    const request = this._subRequest;
    const entity = this._config && this._config.entity;
    this._subscribedTo = entity;
    this._pixels = new Map();
    this._pending = new Map();
    this._loadError = "";
    if (!entity || !this._hass) { this._render(); return; }
    try {
      const unsub = await this._hass.connection.subscribeMessage(
        (msg) => { if (request === this._subRequest) this._onPicture(msg); },
        { type: WS_SUBSCRIBE, entity_id: entity },
      );
      if (request !== this._subRequest) { Promise.resolve(unsub()).catch(() => {}); return; }
      this._unsub = unsub;
    } catch (err) {
      if (request !== this._subRequest) return;
      const code = err && err.code;
      this._loadErrorCode = code;
      if (code === "not_found") this._loadError = this._t("not_found", { entity });
      else if (code === "not_ready") this._loadError = this._t("not_ready");
      else this._loadError = (err && err.message) || String(err);
      this._render();
    }
  }

  _unsubscribe() {
    this._subRequest += 1;
    if (this._unsub) {
      const unsub = this._unsub;
      this._unsub = null;
      Promise.resolve(unsub()).catch(() => {});
    }
    this._subscribedTo = null;
  }

  _onPicture(msg) {
    this._supported = msg.supported !== false;
    this._ledCount = msg.led_count || 0;
    this._perLed = msg.per_led_motion === true;
    // A missing 5th element means "still".
    this._pixels = new Map((msg.pixels || []).map(([led, h, s, v, m]) => [
      led, [h, s, v, this._perLed && typeof m === "string" ? m : "still"]]));
    if (Array.isArray(msg.motions)) this._motions = msg.motions;
    if (!this._perLed && this._tool === "motion") this._setTool("brush");
    if (Array.isArray(msg.directional_motions)) this._directional = msg.directional_motions;
    this._usesDensity = msg.uses_density === true;
    this._grid = this._validGrid(msg.grid);
    this._pattern = typeof msg.pattern === "string" ? msg.pattern : null;
    // Keep the local settings while a change of ours is on its way.
    if (msg.motion && !this._motionSending) this._motion = { ...DEFAULT_MOTION, ...msg.motion };
    this._render();
  }

  _send(extra = {}) {
    if (this._timer) { clearTimeout(this._timer); this._timer = null; }
    const pixels = [...this._pending].map(([led, c]) => (c ? [led, ...c] : [led, 0, 0, 0]));
    this._inflight = new Map([...this._inflight, ...this._pending]);
    this._pending = new Map();
    this._sending = (this._sending || 0) + 1;
    this._error = "";
    this._updateStatus();
    return this._hass.callWS({ type: WS_UPDATE, entity_id: this._config.entity, pixels, ...extra })
      .catch((err) => { this._error = (err && err.message) || String(err); })
      .finally(() => {
        this._sending -= 1;
        if (!this._sending) this._inflight = new Map();
        this._updateStatus();
        this._draw();
      });
  }

  _schedule() {
    if (!this._timer) this._timer = setTimeout(() => { this._timer = null; this._send(); }, SEND_DELAY_MS);
  }

  // ----- picture -----

  // The LED's colour [h, s, v] (never the motion), or null when off.
  _colourOf(led) {
    let entry;
    if (this._pending.has(led)) entry = this._pending.get(led);
    else if (this._inflight.has(led)) entry = this._inflight.get(led);
    else entry = this._pixels.get(led);
    return entry ? entry.slice(0, 3) : null;
  }

  // The LED's motion, as the server will see it once our changes land: off
  // drops the motion, a colour-only change keeps the one underneath.
  _motionOf(led) {
    for (const layer of [this._pending, this._inflight, this._pixels]) {
      if (!layer.has(led)) continue;
      const entry = layer.get(led);
      if (!entry) return "still";
      if (entry.length > 3) return entry[3];
    }
    return "still";
  }

  // value: null (off), [h, s, v] (colour, keeps the motion) or
  // [h, s, v, motion] (colour and motion; per-LED motion lights only).
  _set(led, value) {
    const current = this._colourOf(led);
    if (!value) {
      if (!current) return;
    } else if (sameColour(current, value) && (value.length < 4 || value[3] === this._motionOf(led))) {
      return;
    }
    // A colour-only change on top of an unsent motion change keeps that motion.
    const queued = this._pending.get(led);
    if (value && value.length < 4 && queued && queued.length > 3) value = [...value, queued[3]];
    // Erased then repainted before the send: the LED was off, so it starts still.
    else if (value && value.length < 4 && this._perLed && this._pending.has(led) && queued === null) value = [...value, "still"];
    this._pending.set(led, value);
    this._schedule();
    this._draw();
  }

  // Motion tool: step a lit LED to the next motion in the light's list.
  _cycleMotion(led) {
    const colour = this._colourOf(led);
    if (!colour || !this._perLed) return;
    const list = this._motions.length ? this._motions : ["still"];
    const next = list[(list.indexOf(this._motionOf(led)) + 1) % list.length];
    this._set(led, [...colour, next]);
  }

  _movingCount() {
    if (!this._perLed) return 0;
    let moving = 0;
    for (let led = 1; led <= this._ledCount; led++) {
      if (this._colourOf(led) && this._motionOf(led) !== "still") moving++;
    }
    return moving;
  }

  _usedColours() {
    const seen = new Map();
    for (let led = 1; led <= this._ledCount; led++) {
      const c = this._colourOf(led);
      if (c) seen.set(c.join(","), c);
    }
    return [...seen.values()];
  }

  // ----- user actions -----

  _fill() {
    for (let led = 1; led <= this._ledCount; led++) this._set(led, [...this._brush]);
  }

  _clear() {
    if (!window.confirm(this._t("confirm_clear"))) return;
    for (let led = 1; led <= this._ledCount; led++) this._set(led, null);
  }

  _sendAll() {
    this._send({ full: true });
  }

  _applyPattern() {
    const text = this._root.querySelector(".pattern .paste").value.trim();
    if (!text) return;
    // The pattern replaces the whole picture: drop local changes not sent yet.
    if (this._timer) { clearTimeout(this._timer); this._timer = null; }
    this._pending = new Map();
    this._send({ pattern: text });
  }

  async _copy(field, note) {
    const text = field.value;
    note.textContent = "";
    let copied = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        copied = true;
      }
    } catch (err) {
      copied = false;
    }
    if (!copied) {
      // No clipboard API (plain HTTP): select the text and try the old way.
      field.focus();
      field.select();
      try {
        copied = document.execCommand("copy");
      } catch (err) {
        copied = false;
      }
    }
    note.textContent = this._t(copied ? "copied" : "copy_failed");
    clearTimeout(this._copyTimer);
    this._copyTimer = setTimeout(() => { note.textContent = ""; }, copied ? 2000 : 8000);
  }

  _setMotion(changes) {
    this._motion = { ...this._motion, ...changes };
    this._motionSending += 1;
    this._renderMotion();
    this._send({ motion: changes }).finally(() => { this._motionSending -= 1; });
  }

  _setEffect(effect) {
    this._error = "";
    this._hass.callService("light", "turn_on", { entity_id: this._config.entity, effect })
      .catch((err) => { this._error = (err && err.message) || String(err); this._updateStatus(); });
  }

  _setEffectSpeed(value) {
    const entity = this._speedEntity();
    if (!entity) return;
    this._hass.callService("number", "set_value", { entity_id: entity, value })
      .catch((err) => { this._error = (err && err.message) || String(err); this._updateStatus(); });
  }

  // The effect speed number entity of the light's device (number.py).
  _speedEntity() {
    const entities = this._hass && this._hass.entities;
    const light = entities && this._config && entities[this._config.entity];
    if (!light || !light.device_id) return null;
    // Prefer an entity with the effect_speed translation key; without one,
    // take the device's only number entity of this integration.
    const numbers = Object.values(entities).filter((e) => e.device_id === light.device_id
      && e.platform === DOMAIN && e.entity_id.startsWith("number."));
    const found = numbers.find((e) => e.translation_key === "effect_speed")
      || (numbers.length === 1 ? numbers[0] : null);
    return found && this._hass.states[found.entity_id] ? found.entity_id : null;
  }

  _shift(delta) {
    const count = this._ledCount;
    const colours = [];
    // Per-LED motion lights: the motions move with the colours.
    for (let led = 1; led <= count; led++) {
      const colour = this._colourOf(led);
      colours[led] = colour && this._perLed ? [...colour, this._motionOf(led)] : colour;
    }
    for (let led = 1; led <= count; led++) {
      const from = ((((led - 1 - delta) % count) + count) % count) + 1;
      this._set(led, colours[from] ? [...colours[from]] : null);
    }
  }

  _setBrush(colour, render = true) {
    this._brush = [...colour];
    if (render) this._updateColour();
  }

  _ledAt(event) {
    const rect = this._canvas.getBoundingClientRect();
    const columns = this._columns();
    const cell = rect.width / columns;
    const col = Math.floor((event.clientX - rect.left) / cell);
    const row = Math.floor((event.clientY - rect.top) / cell);
    if (col < 0 || col >= columns || row < 0) return null;
    const grid = this._grid;
    if (grid) {
      // Screen column back to device column, then device index to LED.
      if (row >= grid.rows) return null;
      const devCol = this._mirror() ? grid.columns - 1 - col : col;
      const index = grid.column_major ? devCol * grid.rows + row : row * grid.columns + devCol;
      const gridLed = index + 1;
      return gridLed <= this._ledCount ? gridLed : null;
    }
    const flipped = this._serpentine() && row % 2 === 1;
    const led = row * columns + (flipped ? columns - col : col + 1);
    return led <= this._ledCount ? led : null;
  }

  _cellOf(led) {
    const grid = this._grid;
    if (grid) {
      // LED n is device index n - 1; row 0 is the top. No serpentine on a matrix.
      const i = led - 1;
      const row = grid.column_major ? i % grid.rows : Math.floor(i / grid.columns);
      const devCol = grid.column_major ? Math.floor(i / grid.rows) : i % grid.columns;
      return [row, this._mirror() ? grid.columns - 1 - devCol : devCol];
    }
    const columns = this._columns();
    const row = Math.floor((led - 1) / columns);
    const index = (led - 1) % columns;
    const col = this._serpentine() && row % 2 === 1 ? columns - 1 - index : index;
    return [row, col];
  }

  _serpentine() {
    return !this._config || this._config.serpentine !== false;
  }

  // The card's mirror option, if set, wins over the integration's.
  _mirror() {
    const configured = this._config && this._config.mirror;
    if (typeof configured === "boolean") return configured;
    return !!(this._grid && this._grid.mirror);
  }

  // A grid from the integration, or null when there is none or it is unusable.
  _validGrid(grid) {
    if (!grid || typeof grid !== "object") return null;
    const columns = Math.floor(Number(grid.columns));
    const rows = Math.floor(Number(grid.rows));
    if (!(columns >= 1) || !(rows >= 1)) return null;
    return { columns, rows, column_major: !!grid.column_major, mirror: !!grid.mirror };
  }

  _rows() {
    if (this._grid) return this._grid.rows;
    return Math.ceil((this._ledCount || 40) / this._columns());
  }

  _onPointerDown(event) {
    if (!this._ledCount || !this._supported) return;
    const led = this._ledAt(event);
    if (led === null) return;
    event.preventDefault();
    if (this._tool === "picker") {
      const colour = this._colourOf(led);
      if (colour) this._setBrush(colour);
      this._setTool("brush");
      return;
    }
    // Motion tool: each LED steps once per stroke. Right button still erases.
    const motion = this._tool === "motion" && this._perLed && event.button !== 2;
    let erase = !motion && (this._tool === "eraser" || event.button === 2);
    if (!motion && !erase && sameColour(this._colourOf(led), this._brush)) erase = true;
    this._drag = { erase, motion, done: new Set([led]), led, x: event.clientX, y: event.clientY };
    try {
      this._canvas.setPointerCapture(event.pointerId);
    } catch (err) {
      // Not an active pointer (synthetic event): painting works without capture.
    }
    if (motion) this._cycleMotion(led);
    else this._set(led, erase ? null : [...this._brush]);
  }

  _onPointerMove(event) {
    if (!this._drag) return;
    // Fill the gap a fast drag leaves between two events.
    const { x, y } = this._drag;
    const cell = this._canvas.getBoundingClientRect().width / this._columns();
    const steps = Math.max(1, Math.ceil(Math.hypot(event.clientX - x, event.clientY - y) / (cell / 3)));
    for (let i = 1; i <= steps; i++) {
      const point = { clientX: x + ((event.clientX - x) * i) / steps, clientY: y + ((event.clientY - y) * i) / steps };
      const led = this._ledAt(point);
      if (led === null) continue;
      if (this._drag.motion) {
        if (!this._drag.done.has(led)) {
          this._drag.done.add(led);
          this._cycleMotion(led);
        }
      } else if (led !== this._drag.led) {
        this._drag.led = led;
        this._set(led, this._drag.erase ? null : [...this._brush]);
      }
    }
    this._drag.x = event.clientX;
    this._drag.y = event.clientY;
  }

  _onPointerUp() {
    this._drag = null;
  }

  _setTool(tool) {
    this._tool = tool;
    for (const button of this._root.querySelectorAll("[data-tool]")) {
      button.classList.toggle("active", button.dataset.tool === tool);
    }
  }

  // ----- rendering -----

  _lang() {
    const lang = ((this._config && this._config.language)
      || (this._hass && ((this._hass.locale && this._hass.locale.language) || this._hass.language))
      || "en").slice(0, 2).toLowerCase();
    return STRINGS[lang] ? lang : "en";
  }

  _t(key, vars = {}) {
    const text = STRINGS[this._lang()][key] || STRINGS.en[key] || key;
    return text.replace(/\{(\w+)\}/g, (_, name) => (name in vars ? vars[name] : `{${name}}`));
  }

  _columns() {
    if (this._grid) return this._grid.columns;
    const configured = Number(this._config && this._config.columns);
    if (configured >= 1) return Math.floor(configured);
    // Automatic: at least 10 per row, more until the grid fits in about half
    // the screen, so the controls under it stay in view on a phone.
    const count = this._ledCount || 1;
    const width = (this._canvas && this._canvas.clientWidth) || 360;
    const maxHeight = Math.max(200, window.innerHeight * GRID_SCREEN_SHARE);
    let columns = MIN_AUTO_COLUMNS;
    while (columns < count && Math.ceil(count / columns) * (width / columns) > maxHeight) columns++;
    return columns;
  }

  _build() {
    this.shadowRoot.innerHTML = `
      <style>
        [hidden] { display: none !important; }
        ha-card { padding: 12px 16px 16px; container-type: inline-size; }
        .header { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
        .title { font-size: 1.25em; }
        .status { font-size: 0.85em; color: var(--secondary-text-color); text-align: right; }
        .status.error { color: var(--error-color, #db4437); }
        .message { padding: 16px 0; color: var(--secondary-text-color); }
        .toolbar { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
        .toolbar .spacer { flex: 1; }
        button { display: inline-flex; align-items: center; gap: 4px; padding: 4px 12px; font: inherit;
          border: 1px solid var(--divider-color); border-radius: 18px; cursor: pointer;
          background: var(--card-background-color); color: var(--primary-text-color); }
        button.active { background: var(--primary-color); border-color: var(--primary-color);
          color: var(--text-primary-color, #fff); }
        button ha-icon { --mdc-icon-size: 18px; }
        canvas { display: block; width: 100%; touch-action: none; border-radius: 8px; background: #111; cursor: crosshair; }
        .colour { display: grid; grid-template-columns: auto 1fr; gap: 6px 12px; align-items: center; margin-top: 12px; }
        .brush { width: 44px; height: 44px; border-radius: 50%; grid-row: span 3; border: 2px solid var(--divider-color); }
        label { display: grid; grid-template-columns: 6.5em 1fr 3.5em; align-items: center; gap: 8px; font-size: 0.9em; }
        label span:last-child { text-align: right; font-variant-numeric: tabular-nums; }
        input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 14px; border-radius: 7px; margin: 0; }
        input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 20px; height: 20px; border-radius: 50%;
          background: #fff; border: 2px solid #555; }
        input[type=range]::-moz-range-thumb { width: 16px; height: 16px; border-radius: 50%; background: #fff; border: 2px solid #555; }
        .swatches { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; font-size: 0.85em;
          color: var(--secondary-text-color); }
        .swatches .name { min-width: 6.5em; }
        .swatch { width: 26px; height: 26px; padding: 0; border-radius: 50%; border: 2px solid var(--divider-color); }
        .swatch.current { border-color: var(--primary-color); box-shadow: 0 0 0 2px var(--primary-color); }
        .tabs { display: flex; gap: 6px; margin-top: 10px; }
        .tabs button { flex: 1; justify-content: center; }
        .tabs .moving { color: var(--primary-color); font-size: 0.8em; }
        .tabs button.active .moving { color: inherit; }
        .motion, .effects { display: grid; gap: 6px; margin-top: 12px; }
        .effects label.choice { grid-template-columns: 6.5em 1fr; }
        .effects select { width: 100%; min-width: 0; font: inherit; padding: 4px 6px; border-radius: 6px; border: 1px solid var(--divider-color);
          background: var(--card-background-color); color: var(--primary-text-color); }
        .effects input[type=range] { background: var(--divider-color); }
        .effects .note { font-size: 0.85em; color: var(--secondary-text-color); }
        .effects .picture { justify-self: start; }
        .motion label.choice { grid-template-columns: 6.5em 1fr auto; }
        .motion select { width: 100%; min-width: 0; font: inherit; padding: 4px 6px; border-radius: 6px; border: 1px solid var(--divider-color);
          background: var(--card-background-color); color: var(--primary-text-color); }
        .motion input[type=range] { background: var(--divider-color); }
        .motion .dir { min-width: 3em; justify-content: center; font-size: 1.1em; }
        .shift { display: flex; align-items: center; gap: 6px; font-size: 0.9em; }
        .shift span { min-width: 6.5em; }
        .pattern { display: grid; gap: 6px; margin-top: 12px; }
        .pattern .note, .pattern .field > span { font-size: 0.85em; color: var(--secondary-text-color); }
        .pattern .field { display: grid; gap: 4px; }
        .pattern textarea { width: 100%; box-sizing: border-box; font: 0.85em monospace; padding: 4px 6px; resize: vertical;
          border-radius: 6px; border: 1px solid var(--divider-color); background: var(--card-background-color);
          color: var(--primary-text-color); }
        .pattern .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
        .pattern .copied { font-size: 0.85em; color: var(--secondary-text-color); }
        .legend { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin: -4px 0 8px;
          font-size: 0.8em; color: var(--secondary-text-color); }
        .legend .marks { display: inline-flex; flex-wrap: wrap; gap: 4px 10px; }
        .legend .marks > span { display: inline-flex; align-items: center; gap: 3px; }
        .legend svg.mark { width: 14px; height: 14px; }
        .help { margin-top: 10px; font-size: 0.8em; color: var(--secondary-text-color); }
        @container (max-width: 480px) {
          ha-card { padding: 10px 10px 12px; }
          .toolbar button { padding: 6px 10px; }
          .toolbar button span { display: none; }
          .tabs button { padding: 4px 6px; }
          .motion label.choice { grid-template-columns: 1fr auto; }
          .motion label.choice > span:first-child { display: none; }
          .effects label.choice { grid-template-columns: 1fr; }
          .effects label.choice > span:first-child { display: none; }
          label { grid-template-columns: 5.5em 1fr 3em; }
          .swatches .name { min-width: 100%; }
        }
      </style>
      <ha-card>
        <div class="header"><span class="title"></span><span class="status"></span></div>
        <div class="message" hidden></div>
        <div class="body">
          <div class="toolbar">
            <button data-tool="brush"><ha-icon icon="mdi:brush"></ha-icon><span data-text="brush"></span></button>
            <button data-tool="motion" hidden><ha-icon icon="mdi:motion-play-outline"></ha-icon><span data-text="motion_tool"></span></button>
            <button data-tool="eraser"><ha-icon icon="mdi:eraser"></ha-icon><span data-text="eraser"></span></button>
            <button data-tool="picker"><ha-icon icon="mdi:eyedropper"></ha-icon><span data-text="picker"></span></button>
            <span class="spacer"></span>
            <button data-action="fill"><ha-icon icon="mdi:format-color-fill"></ha-icon><span data-text="fill"></span></button>
            <button data-action="clear"><ha-icon icon="mdi:delete-outline"></ha-icon><span data-text="clear"></span></button>
            <button data-action="send"><ha-icon icon="mdi:send"></ha-icon><span data-text="send_all"></span></button>
          </div>
          <div class="legend" hidden><span data-text="legend"></span><span class="marks"></span></div>
          <canvas></canvas>
          <div class="tabs">
            <button data-tab="colour"><ha-icon icon="mdi:palette"></ha-icon><span data-text="colour"></span></button>
            <button data-tab="motion"><ha-icon icon="mdi:motion-play-outline"></ha-icon><span data-text="motion"></span>
              <span class="moving" hidden>●</span></button>
            <button data-tab="effects"><ha-icon icon="mdi:auto-fix"></ha-icon><span data-text="effects"></span>
              <span class="moving" hidden>●</span></button>
            <button data-tab="pattern" hidden><ha-icon icon="mdi:clipboard-text-outline"></ha-icon><span data-text="pattern"></span></button>
          </div>
          <div class="panel" data-panel="colour">
          <div class="colour">
            <div class="brush"></div>
            <label><span data-text="hue"></span><input type="range" data-part="0" min="0" max="359"><span></span></label>
            <label><span data-text="saturation"></span><input type="range" data-part="1" min="0" max="100"><span></span></label>
            <label><span data-text="brightness"></span><input type="range" data-part="2" min="1" max="100"><span></span></label>
          </div>
          <div class="swatches presets"><span class="name" data-text="presets"></span></div>
          <div class="swatches used"><span class="name" data-text="used"></span></div>
          </div>
          <div class="panel motion" data-panel="motion">
            <label class="choice"><span data-text="motion"></span><select></select>
              <button class="dir" title=""></button></label>
            <label data-show="density"><span data-text="density"></span>
              <input type="range" data-motion="density" min="1" max="100"><span></span></label>
            <label data-show="speed"><span data-text="speed"></span>
              <input type="range" data-motion="speed" min="1" max="100"><span></span></label>
            <div class="shift"><span data-text="shift"></span>
              <button data-shift="-1"><ha-icon icon="mdi:chevron-left"></ha-icon></button>
              <button data-shift="1"><ha-icon icon="mdi:chevron-right"></ha-icon></button></div>
          </div>
          <div class="panel effects" data-panel="effects">
            <div class="note" data-show="no_effects" data-text="no_effects"></div>
            <label class="choice" data-show="effect_list"><span data-text="effect"></span><select></select></label>
            <label data-show="effect_speed"><span data-text="speed"></span>
              <input type="range" min="0" max="100"><span></span></label>
            <div class="note" data-show="effect_on" data-text="effects_help"></div>
            <button class="picture" data-show="effect_on"><ha-icon icon="mdi:draw"></ha-icon><span data-text="show_picture"></span></button>
          </div>
          <div class="panel pattern" data-panel="pattern">
            <div class="note" data-text="pattern_help"></div>
            <div class="field"><span data-text="pattern_current"></span><textarea class="current" rows="2" readonly></textarea></div>
            <div class="row"><button data-pattern="copy"><ha-icon icon="mdi:content-copy"></ha-icon><span data-text="copy_pattern"></span></button>
              <span class="copied" data-note="copy"></span></div>
            <div class="field"><span data-text="pattern_paste"></span>
              <textarea class="paste" rows="2" placeholder="#FF0000*15, #0000FF*45" spellcheck="false"></textarea></div>
            <div class="row"><button data-pattern="apply"><ha-icon icon="mdi:check"></ha-icon><span data-text="apply_pattern"></span></button></div>
            <div class="field"><span data-text="automation"></span><textarea class="yaml" rows="6" readonly></textarea></div>
            <div class="row"><button data-pattern="copy_yaml"><ha-icon icon="mdi:content-copy"></ha-icon><span data-text="copy_automation"></span></button>
              <span class="copied" data-note="copy_yaml"></span></div>
          </div>
          <div class="help" data-text="help"></div>
        </div>
      </ha-card>`;
    this._root = this.shadowRoot;
    this._canvas = this._root.querySelector("canvas");
    this._canvas.addEventListener("pointerdown", (e) => this._onPointerDown(e));
    this._canvas.addEventListener("pointermove", (e) => this._onPointerMove(e));
    this._canvas.addEventListener("pointerup", () => this._onPointerUp());
    this._canvas.addEventListener("pointercancel", () => this._onPointerUp());
    this._canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    for (const button of this._root.querySelectorAll("[data-tool]")) {
      button.addEventListener("click", () => this._setTool(button.dataset.tool));
    }
    const actions = { fill: () => this._fill(), clear: () => this._clear(), send: () => this._sendAll() };
    for (const button of this._root.querySelectorAll("[data-action]")) {
      button.addEventListener("click", () => actions[button.dataset.action]());
    }
    for (const input of this._root.querySelectorAll(".colour input[type=range]")) {
      input.addEventListener("input", () => {
        this._brush[Number(input.dataset.part)] = Number(input.value);
        this._updateColour();
      });
    }
    for (const button of this._root.querySelectorAll("[data-tab]")) {
      button.addEventListener("click", () => {
        this._tab = button.dataset.tab;
        // Per-LED motion lights: the Motion tab and the Motion tool go
        // together, so a click on an LED there changes its motion rather than
        // painting (or turning off) the LED. Leaving the tab goes back to the brush.
        if (this._perLed) {
          if (this._tab === "motion") this._setTool("motion");
          else if (this._tool === "motion") this._setTool("brush");
        }
        this._renderTabs();
      });
    }
    const motionSelect = this._root.querySelector(".motion select");
    motionSelect.addEventListener("change", () => this._setMotion({ name: motionSelect.value }));
    this._root.querySelector(".motion .dir").addEventListener(
      "click", () => this._setMotion({ reverse: !this._motion.reverse }),
    );
    for (const input of this._root.querySelectorAll(".motion input[type=range]")) {
      const key = input.dataset.motion;
      input.addEventListener("input", () => { input.nextElementSibling.textContent = `${input.value}%`; });
      input.addEventListener("change", () => this._setMotion({ [key]: Number(input.value) }));
    }
    const effectSelect = this._root.querySelector(".effects select");
    effectSelect.addEventListener("change", () => { if (effectSelect.value) this._setEffect(effectSelect.value); });
    const speedInput = this._root.querySelector(".effects input[type=range]");
    speedInput.addEventListener("input", () => { speedInput.nextElementSibling.textContent = `${speedInput.value}%`; });
    speedInput.addEventListener("change", () => this._setEffectSpeed(Number(speedInput.value)));
    this._root.querySelector(".effects .picture").addEventListener("click", () => this._sendAll());
    const patternPanel = this._root.querySelector(".pattern");
    patternPanel.querySelector('[data-pattern="copy"]').addEventListener("click", () => this._copy(
      patternPanel.querySelector(".current"), patternPanel.querySelector('[data-note="copy"]')));
    patternPanel.querySelector('[data-pattern="copy_yaml"]').addEventListener("click", () => this._copy(
      patternPanel.querySelector(".yaml"), patternPanel.querySelector('[data-note="copy_yaml"]')));
    patternPanel.querySelector('[data-pattern="apply"]').addEventListener("click", () => this._applyPattern());
    for (const button of this._root.querySelectorAll(".shift button")) {
      button.addEventListener("click", () => this._shift(Number(button.dataset.shift)));
    }
    const presets = this._root.querySelector(".presets");
    for (const colour of PRESETS) presets.appendChild(this._swatch(colour));
    this._setTool(this._tool);
    if (this.isConnected) this.connectedCallback();
  }

  _swatch(colour) {
    const button = document.createElement("button");
    button.className = "swatch";
    button.style.background = css(colour);
    button.title = `${colour[0]}° · ${colour[1]}% · ${colour[2]}%`;
    button.dataset.colour = colour.join(",");
    button.addEventListener("click", () => this._setBrush(colour));
    return button;
  }

  _render() {
    if (!this._root || !this._hass) return;
    for (const el of this._root.querySelectorAll("[data-text]")) el.textContent = this._t(el.dataset.text);
    // Icon-only toolbar on narrow cards: keep the name as a tooltip
    for (const el of this._root.querySelectorAll(".toolbar button [data-text]")) {
      el.parentElement.title = el.textContent;
      el.parentElement.setAttribute("aria-label", el.textContent);
    }
    this._renderTabs();
    this._renderPerLed();
    const entity = this._config && this._config.entity;
    const state = entity && this._hass.states[entity];
    if (!this._ledCount && state && state.attributes.led_count) this._ledCount = state.attributes.led_count;
    let message = "";
    if (!entity) message = this._t("no_entity");
    else if (this._loadError) message = this._loadError;
    else if (!this._supported) message = this._t("not_supported");
    else if (!this._ledCount) message = this._t("waiting");
    const box = this._root.querySelector(".message");
    box.hidden = !message;
    box.textContent = message;
    this._root.querySelector(".body").hidden = !!message;
    this._updateHeader();
    this._updateColour();
    this._renderMotion();
    this._renderEffects();
    this._renderPattern();
    this._draw();
  }

  _renderPattern() {
    if (!this._root) return;
    // An integration without pattern support sends no pattern: no tab.
    const available = this._pattern !== null;
    this._root.querySelector('[data-tab="pattern"]').hidden = !available;
    if (!available && this._tab === "pattern") { this._tab = "colour"; this._renderTabs(); }
    const panel = this._root.querySelector(".pattern");
    const pattern = this._pattern || "";
    panel.querySelector(".current").value = pattern;
    // A YAML double-quoted string: a JSON string is one, and # needs quoting.
    const entity = (this._config && this._config.entity) || "light.my_lamp";
    panel.querySelector(".yaml").value = [
      `action: ${DOMAIN}.set_paint_pattern`,
      "target:",
      `  entity_id: ${entity}`,
      "data:",
      `  pattern: ${JSON.stringify(pattern)}`,
    ].join("\n");
  }

  _renderTabs() {
    if (!this._root) return;
    for (const button of this._root.querySelectorAll("[data-tab]")) {
      button.classList.toggle("active", button.dataset.tab === this._tab);
    }
    for (const panel of this._root.querySelectorAll("[data-panel]")) {
      panel.hidden = panel.dataset.panel !== this._tab;
    }
  }

  _motionLabel(name) {
    const names = STRINGS[this._lang()].motions;
    // A motion the card has no name for (another light type): tidy the key.
    return names[name] || STRINGS.en.motions[name]
      || name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  }

  // Per-LED motion lights: the motion tool and the legend of its marks.
  _renderPerLed() {
    if (!this._root) return;
    this._root.querySelector('[data-tool="motion"]').hidden = !this._perLed;
    const legend = this._root.querySelector(".legend");
    legend.hidden = !this._perLed;
    if (!this._perLed) return;
    const marked = this._motions.filter((name) => name !== "still");
    const key = marked.join(",") + this._lang();
    const marks = legend.querySelector(".marks");
    if (marks.dataset.key === key) return;
    marks.dataset.key = key;
    marks.replaceChildren(...marked.map((name) => {
      const item = document.createElement("span");
      item.innerHTML = markSvg(name);
      item.append(this._motionLabel(name));
      return item;
    }));
  }

  _updateMovingDot() {
    if (!this._root) return;
    const moving = this._perLed ? this._movingCount() > 0 : this._motion.name !== "still";
    this._root.querySelector('[data-tab="motion"] .moving').hidden = !moving;
  }

  _renderMotion() {
    if (!this._root) return;
    this._updateMovingDot();
    const select = this._root.querySelector(".motion select");
    const key = this._motions.join(",") + this._lang();
    if (select.dataset.key !== key) {
      select.dataset.key = key;
      select.replaceChildren(...this._motions.map((name) => {
        const option = document.createElement("option");
        option.value = name;
        option.textContent = this._motionLabel(name);
        return option;
      }));
    }
    // Per-LED motion lights: the motion tool sets the motions, no picker.
    this._root.querySelector(".motion label.choice").hidden = this._perLed;
    const motion = this._motion;
    select.value = motion.name;
    const dir = this._root.querySelector(".motion .dir");
    dir.hidden = !this._directional.includes(motion.name);
    dir.textContent = motion.reverse ? "←" : "→";
    dir.title = this._t("direction");
    for (const input of this._root.querySelectorAll(".motion input[type=range]")) {
      const value = motion[input.dataset.motion];
      input.value = value;
      input.nextElementSibling.textContent = `${value}%`;
    }
    // Density only when the integration says the light has a density setting,
    // and then for every motion but still. Per-LED motion lights: the speed
    // (and density) apply to every LED, so always shown.
    const still = !this._perLed && motion.name === "still";
    this._root.querySelector('[data-show="density"]').hidden = !this._usesDensity || still;
    this._root.querySelector('[data-show="speed"]').hidden = still;
  }

  _renderEffects() {
    if (!this._root || !this._hass) return;
    const state = this._config && this._hass.states[this._config.entity];
    const attrs = (state && state.attributes) || {};
    const effects = Array.isArray(attrs.effect_list) ? attrs.effect_list : [];
    const current = state && state.state === "on" && attrs.effect ? attrs.effect : "";
    const panel = this._root.querySelector(".effects");
    const select = panel.querySelector("select");
    const key = effects.join("\n") + this._lang();
    if (select.dataset.key !== key) {
      select.dataset.key = key;
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.disabled = true;
      placeholder.textContent = this._t("choose_effect");
      select.replaceChildren(placeholder, ...effects.map((name) => {
        const option = document.createElement("option");
        option.value = name;
        option.textContent = name;
        return option;
      }));
    }
    select.value = effects.includes(current) ? current : "";
    const speedEntity = this._speedEntity();
    const input = panel.querySelector("input[type=range]");
    // Not while the slider is being dragged: a state update would make it jump.
    if (speedEntity && this.shadowRoot.activeElement !== input) {
      const speed = this._hass.states[speedEntity];
      const value = Math.round(Number(speed.state));
      if (Number.isFinite(value)) {
        input.min = speed.attributes.min !== undefined ? speed.attributes.min : 0;
        input.max = speed.attributes.max !== undefined ? speed.attributes.max : 100;
        input.value = value;
        input.nextElementSibling.textContent = `${value}%`;
      }
    }
    const show = {
      no_effects: !effects.length,
      effect_list: !!effects.length,
      effect_speed: !!effects.length && !!speedEntity,
      effect_on: !!current,
    };
    for (const el of panel.querySelectorAll("[data-show]")) el.hidden = !show[el.dataset.show];
    this._root.querySelector('[data-tab="effects"] .moving').hidden = !current;
    this._updateStatus();
  }

  _updateHeader() {
    if (!this._root || !this._hass) return;
    const entity = this._config && this._config.entity;
    const state = entity && this._hass.states[entity];
    this._root.querySelector(".title").textContent =
      (this._config && this._config.title) || (state && state.attributes.friendly_name) || entity || "iDeal LED";
    this._updateStatus();
  }

  _updateStatus() {
    if (!this._root) return;
    const status = this._root.querySelector(".status");
    const state = this._config && this._hass && this._hass.states[this._config.entity];
    let text;
    if (this._error) text = this._t("send_failed", { error: this._error });
    else if (state && state.state === "unavailable") text = this._t("unavailable");
    else if (this._sending) text = this._t("sending");
    else if (state && state.state === "on" && state.attributes.effect) {
      text = this._t("effect_on", { effect: state.attributes.effect });
    } else if (this._ledCount) {
      let lit = 0;
      for (let led = 1; led <= this._ledCount; led++) if (this._colourOf(led)) lit++;
      text = this._t("lit", { lit, count: this._ledCount });
      const moving = this._movingCount();
      if (moving) text += ` · ${this._t("moving_count", { moving })}`;
    } else text = "";
    status.textContent = text;
    status.classList.toggle("error", !!this._error);
  }

  _updateColour() {
    if (!this._root) return;
    const [h, s, v] = this._brush;
    this._root.querySelector(".brush").style.background = css(this._brush);
    const inputs = this._root.querySelectorAll(".colour input[type=range]");
    const units = ["°", "%", "%"];
    inputs.forEach((input, i) => {
      input.value = this._brush[i];
      input.nextElementSibling.textContent = `${this._brush[i]}${units[i]}`;
    });
    const hues = [0, 60, 120, 180, 240, 300, 360].map((x) => css([x, s, v])).join(", ");
    inputs[0].style.background = `linear-gradient(to right, ${hues})`;
    inputs[1].style.background = `linear-gradient(to right, ${css([h, 0, v])}, ${css([h, 100, v])})`;
    inputs[2].style.background = `linear-gradient(to right, ${css([h, s, 1])}, ${css([h, s, 100])})`;
    for (const swatch of this._root.querySelectorAll(".swatch")) {
      swatch.classList.toggle("current", swatch.dataset.colour === this._brush.join(","));
    }
  }

  _draw() {
    if (this._frame) return;
    this._frame = requestAnimationFrame(() => {
      this._frame = null;
      this._drawNow();
    });
  }

  _drawNow() {
    const canvas = this._canvas;
    if (!canvas || !this._ledCount) return;
    const columns = this._columns();
    const rows = this._rows();
    const width = canvas.clientWidth;
    if (!width) return;
    const cell = width / columns;
    const ratio = window.devicePixelRatio || 1;
    canvas.style.height = `${rows * cell}px`;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(rows * cell * ratio);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, rows * cell);
    const radius = cell * 0.38;
    const numbers = this._config.show_numbers && cell >= 22;
    ctx.font = `${Math.max(8, Math.floor(cell * 0.3))}px sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let led = 1; led <= this._ledCount; led++) {
      const [row, col] = this._cellOf(led);
      const x = col * cell + cell / 2;
      const y = row * cell + cell / 2;
      const colour = this._colourOf(led);
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fillStyle = colour ? css(colour) : "#2b2b2b";
      ctx.fill();
      ctx.lineWidth = 1;
      ctx.strokeStyle = colour ? "rgba(255,255,255,0.35)" : "#444";
      ctx.stroke();
      if (numbers) {
        const light = colour && colour[2] > 60 && (colour[1] < 50 || (colour[0] > 40 && colour[0] < 200));
        ctx.fillStyle = light ? "#000" : "#bbb";
        ctx.fillText(String(led), x, y);
      }
      if (this._perLed && colour) {
        const motion = this._motionOf(led);
        if (motion !== "still") this._drawMark(ctx, motion, x + radius * 0.72, y - radius * 0.72, cell);
      }
    }
    this._updateMovingDot();
    this._updateStatus();
    this._updateUsed();
  }

  // A motion badge: dark disc with a white rim and a white glyph, readable on
  // any LED colour. Same shapes as markSvg() in the legend.
  _drawMark(ctx, motion, cx, cy, cell) {
    const r = Math.max(4.5, cell * 0.17);
    ctx.save();
    ctx.translate(cx, cy);
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.95, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.8)";
    ctx.fill();
    ctx.lineWidth = Math.max(1, r * 0.12);
    ctx.strokeStyle = "#fff";
    ctx.stroke();
    ctx.scale(r, r);
    ctx.fillStyle = "#fff";
    if (motion === "breathe") {
      ctx.lineWidth = 0.24;
      ctx.lineCap = "round";
      ctx.stroke(new Path2D(BREATHE_WAVE));
    } else if (motion === "flash") {
      ctx.beginPath();
      FLASH_BOLT.forEach(([px, py], i) => (i ? ctx.lineTo(px, py) : ctx.moveTo(px, py)));
      ctx.closePath();
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.arc(0, 0, 0.3, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  _updateUsed() {
    const box = this._root.querySelector(".used");
    const colours = this._usedColours();
    const key = colours.map((c) => c.join(",")).join(";");
    if (key === this._usedKey) return;
    this._usedKey = key;
    for (const swatch of [...box.querySelectorAll(".swatch")]) swatch.remove();
    for (const colour of colours) box.appendChild(this._swatch(colour));
    box.hidden = !colours.length;
    this._updateColour();
  }
}

if (!customElements.get(CARD_TYPE)) {
  customElements.define(CARD_TYPE, IdealLedPaintCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: CARD_TYPE,
    name: "iDeal LED paint",
    description: "Paint the LEDs of a light one by one, or pick one of its effects.",
  });
}
