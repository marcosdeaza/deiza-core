import { gas55Ready, gas55Live, gas55Media } from '@/lib/gas55Launch';
import { liquid55Live, solid55Live, liquid6Live } from '@/lib/launch';
/**
 * Deiza news timeline — product announcements shown at /noticias.
 * Newest first. `art` picks the hand-drawn illustration (see Sketch.tsx).
 */
export type NewsArt = 'drop' | 'rose' | 'layers' | 'code' | 'image' | 'search' | 'eye' | 'link' | 'chat';

export interface NewsItem {
  id: string;
  date: string;            // ISO
  tag: { es: string; en: string };
  title: { es: string; en: string };
  excerpt: { es: string; en: string };
  body: { es: string[]; en: string[] };   // paragraphs
  art: NewsArt;
  hero?: string;           // optional artwork path (public/)
  mural?: { src: string; caption: { es: string; en: string }; after: number };  // wide artwork placed after paragraph `after`
  upcoming?: boolean;
}


const LIQUID55_PRE = {
  "tag": {
    "es": "Próximamente",
    "en": "Coming soon"
  },
  "title": {
    "es": "Liquid 5.5: un océano de posibilidades, el 12 de octubre",
    "en": "Liquid 5.5: an ocean of possibilities, arriving October 12"
  },
  "excerpt": {
    "es": "El Liquid más capaz de todos los tiempos llega a todos los planes, también al gratuito. Más profundidad cuando hace falta, un millón de tokens de contexto y la rapidez de Liquid.",
    "en": "The most capable Liquid ever arrives on every plan, including free. More depth when needed, a million-token context window and the speed of Liquid."
  },
  "body": {
    "es": [
      "El 12 de octubre llega Liquid 5.5, el Liquid más capaz de todos los tiempos. Estará disponible en todos los planes, también en el gratuito, y será el Liquid por defecto del chat y de Work. Hasta entonces, Liquid 5.1 sigue siendo el modelo activo.",
      "Se acerca mucho al rendimiento de Solid 5 porque comparte base con él. La diferencia está en cómo piensa: Liquid profundiza solo cuando la pregunta lo pide y sigue siendo rápido en la conversación de cada día. Solid 5 sigue siendo el modelo más capaz de Deiza.",
      "Es el primer Liquid con una ventana de contexto de un millón de tokens. Más espacio para mantener el hilo de una conversación larga, volver a los requisitos iniciales y trabajar con documentos extensos sin perder de vista lo que has pedido.",
      "Entiende imágenes, capturas y documentos, como ya hacía Liquid 5.1. La mejora se nota en conversaciones largas, en la búsqueda web y en Work, el agente que navega, busca fotos y entrega presentaciones y PDF.",
      "Liquid 5.1 se queda disponible en Más modelos como generación anterior. El 12 de octubre el cambio será automático: podrás seguir con el nuevo Liquid o elegir 5.1 cuando lo prefieras. Deiza Code y la API adoptan también Liquid 5.5 el 12 de octubre. El alias de Liquid se actualiza automáticamente y el identificador de Liquid 5.1 sigue disponible."
    ],
    "en": [
      "Liquid 5.5 arrives on October 12: the most capable Liquid ever. It will be available on every plan, including free, and become the default Liquid in chat and Work. Until then, Liquid 5.1 remains the active model.",
      "It comes very close to Solid 5 in performance because they share a foundation. The difference is how it thinks: Liquid goes deeper only when the question calls for it and stays fast in everyday conversation. Solid 5 remains Deiza’s most capable model.",
      "It is the first Liquid with a one-million-token context window. More room to keep track of a long conversation, return to the original requirements and work with lengthy documents while keeping your request in view.",
      "It understands images, screenshots and documents, as Liquid 5.1 already did. The improvements show in long conversations, web search and Work, the agent that browses, finds photos and delivers presentations and PDFs.",
      "Liquid 5.1 remains available in More models as the previous generation. The change will happen automatically on October 12: keep using the new Liquid or choose 5.1 whenever you prefer. Deiza Code and the API also adopt Liquid 5.5 on October 12. The Liquid alias updates automatically, while the Liquid 5.1 identifier remains available."
    ]
  }
};
const LIQUID55_LIVE = {
  "tag": {
    "es": "Ya disponible",
    "en": "Available now"
  },
  "title": {
    "es": "Liquid 5.5: un océano de posibilidades",
    "en": "Liquid 5.5: an ocean of possibilities"
  },
  "excerpt": {
    "es": "El Liquid más capaz de todos los tiempos ya está en todos los planes, también en el gratuito. Más profundidad cuando hace falta, un millón de tokens de contexto y la rapidez de Liquid.",
    "en": "The most capable Liquid ever is now on every plan, including free. More depth when needed, a million-token context window and the speed of Liquid."
  },
  "body": {
    "es": [
      "Liquid 5.5 ya está disponible: el Liquid más capaz de todos los tiempos. Llega a todos los planes, también al gratuito, y es el Liquid por defecto del chat y de Work.",
      "Se acerca mucho al rendimiento de Solid 5 porque comparte base con él. La diferencia está en cómo piensa: Liquid profundiza solo cuando la pregunta lo pide y sigue siendo rápido en la conversación de cada día. Solid 5 sigue siendo el modelo más capaz de Deiza.",
      "Es el primer Liquid con una ventana de contexto de un millón de tokens. Más espacio para mantener el hilo de una conversación larga, volver a los requisitos iniciales y trabajar con documentos extensos sin perder de vista lo que has pedido.",
      "Entiende imágenes, capturas y documentos, como ya hacía Liquid 5.1. La mejora se nota en conversaciones largas, en la búsqueda web y en Work, el agente que navega, busca fotos y entrega presentaciones y PDF.",
      "Liquid 5.1 sigue disponible en Más modelos como generación anterior. Liquid 5.5 es ahora la opción por defecto: puedes seguir con el nuevo Liquid o elegir 5.1 cuando lo prefieras. Deiza Code y la API adoptan también Liquid 5.5 el 12 de octubre. El alias de Liquid se actualiza automáticamente y el identificador de Liquid 5.1 sigue disponible."
    ],
    "en": [
      "Liquid 5.5 is now available: the most capable Liquid ever. It is included in every plan, including free, and is the default Liquid in chat and Work.",
      "It comes very close to Solid 5 in performance because they share a foundation. The difference is how it thinks: Liquid goes deeper only when the question calls for it and stays fast in everyday conversation. Solid 5 remains Deiza’s most capable model.",
      "It is the first Liquid with a one-million-token context window. More room to keep track of a long conversation, return to the original requirements and work with lengthy documents while keeping your request in view.",
      "It understands images, screenshots and documents, as Liquid 5.1 already did. The improvements show in long conversations, web search and Work, the agent that browses, finds photos and delivers presentations and PDFs.",
      "Liquid 5.1 remains available in More models as the previous generation. Liquid 5.5 is now the default: keep using the new Liquid or choose 5.1 whenever you prefer. Deiza Code and the API also adopt Liquid 5.5 on October 12. The Liquid alias updates automatically, while the Liquid 5.1 identifier remains available."
    ]
  }
};

const SOLID55 = {
  tag: { es: 'Modelo', en: 'Model' },
  title: { es: 'Solid 5.5: la luna llena de Solid', en: 'Solid 5.5: the full moon of Solid' },
  excerpt: {
    es: 'El Solid más preciso de todos los tiempos llega hoy al chat y a Work para los planes de pago. Hiperpreciso, con un millón de tokens de contexto y visión.',
    en: 'The most precise Solid ever arrives today in chat and Work on the paid plans. Hyper-precise, with a million-token context window and vision.',
  },
  body: {
    es: [
      'Solid 5.5 ya está disponible en el chat y en Work para los planes Friend y Signet. Es el Solid más preciso de todos los tiempos y el modelo más capaz de Deiza: pensado para los trabajos en los que no hay margen de error.',
      'La diferencia está en el rigor. Solid 5.5 entiende el problema entero antes de responder, comprueba cada paso y contrasta con la búsqueda lo que pueda haber cambiado. Cuando algo no está verificado, lo dice. Es el modelo para programar, investigar, analizar documentos largos y resolver lo difícil a la primera.',
      'Estrena una ventana de contexto de un millón de tokens y lee imágenes, capturas y documentos. Mantiene el hilo en conversaciones larguísimas: los requisitos de hace muchos mensajes siguen vigentes salvo que los cambies.',
      'Solid 5 sigue disponible en Más modelos como generación anterior, para quien prefiera seguir con él. Liquid 5.5 continúa como el modelo por defecto para el día a día y está disponible en todos los planes.',
      'Deiza Code y la API incorporan Solid 5.5 hoy. El alias de Solid se actualiza automáticamente, el identificador deiza-solid-5.5 ya está disponible y deiza-solid-5 sigue funcionando.',
    ],
    en: [
      'Solid 5.5 is now available in chat and Work on the Friend and Signet plans. It is the most precise Solid ever and Deiza’s most capable model, built for work where there is no room for error.',
      'The difference is rigour. Solid 5.5 understands the whole problem before answering, checks every step and uses search to confirm anything that may have changed. When something is not verified, it says so. It is the model for coding, research, long documents and getting the hard things right the first time.',
      'It brings a one-million-token context window and reads images, screenshots and documents. It keeps the thread in very long conversations: requirements from many messages ago still apply unless you change them.',
      'Solid 5 remains available in More models as the previous generation, for anyone who prefers to stay with it. Liquid 5.5 continues as the everyday default and is available on every plan.',
      'Deiza Code and the API adopt Solid 5.5 today. The Solid alias updates automatically, the deiza-solid-5.5 identifier is available and deiza-solid-5 keeps working.',
    ],
  },
};


/** liquid 6 v1: announced on 8 Nov for Friday 13; brought forward and live since 9 Nov 2026. */
const LIQUID6 = () => {
  const live = liquid6Live();
  return {
    tag: live ? { es: 'Ya disponible', en: 'Available now' } : { es: 'Próximamente · viernes 13', en: 'Coming soon · Friday 13' },
    title: live
      ? { es: 'Liquid 6: más ligero, más ágil', en: 'Liquid 6: lighter, quicker' }
      : { es: 'Liquid 6 llega el viernes 13 de noviembre', en: 'Liquid 6 arrives on Friday, November 13' },
    excerpt: live
      ? { es: 'El nuevo Liquid ya está en el chat y en Work, en todos los planes. Gasta menos cuota por mensaje que Liquid 5.5 y razona solo cuando hace falta.', en: 'The new Liquid is now in chat and Work on every plan. It uses less quota per message than Liquid 5.5 and reasons only when it pays off.' }
      : { es: 'El nuevo Liquid llega al chat y a Work en todos los planes, también al gratuito. Gasta menos cuota por mensaje que Liquid 5.5 y razona solo cuando hace falta.', en: 'The new Liquid comes to chat and Work on every plan, including free. It uses less quota per message than Liquid 5.5 and reasons only when it pays off.' },
    body: {
      es: [
        live
          ? 'Liquid 6 ya está disponible en el chat y en Work, en todos los planes, también en el gratuito. Es el nuevo Liquid por defecto.'
          : 'El viernes 13 de noviembre de 2026 a las 00:00, hora peninsular española, llega Liquid 6 al chat y a Work en todos los planes, también en el gratuito. Hasta entonces aparece anunciado en el selector de modelos y todavía no se puede elegir; Liquid 5.5 sigue siendo el modelo activo.',
        'Liquid 6 es más eficiente: cada mensaje consume menos cuota que con Liquid 5.5, así que tu ventana de uso da para más conversación con el mismo plan.',
        'Piensa con cabeza. En la conversación de cada día contesta directo; en matemáticas, lógica o código difícil se toma el razonamiento que haga falta. Y nunca te deja esperando: si en unos segundos no ha empezado a responder, Deiza contesta igualmente para que el chat no se quede pensando.',
        'Entiende imágenes, capturas y documentos, busca en la web cuando el dato puede haber cambiado y usa las herramientas de Work para navegar, buscar fotos y entregar presentaciones y PDF.',
        live
          ? 'Liquid 5.5 sigue disponible en Más modelos como generación anterior. Liquid 5.1 se ha retirado: si lo tenías elegido, ahora usas Liquid 5.5. Liquid 6 también es ya el Liquid de Deiza Code y de la API.'
          : 'El cambio será automático. Liquid 5.5 se queda en Más modelos como generación anterior y Liquid 5.1 se retira: quien lo tenga elegido pasará a Liquid 5.5. Deiza Code y la API siguen con su Liquid actual por ahora.',
      ],
      en: [
        live
          ? 'Liquid 6 is now available in chat and Work on every plan, including free. It is the new default Liquid.'
          : 'Liquid 6 arrives in chat and Work on Friday, November 13, 2026 at 00:00 Europe/Madrid, on every plan including free. Until then it is announced in the model picker and cannot be selected yet; Liquid 5.5 remains the active model.',
        'Liquid 6 is more efficient: each message uses less quota than with Liquid 5.5, so your usage window goes further on the same plan.',
        'It thinks with judgement. In everyday conversation it answers directly; for maths, logic or hard code it takes the reasoning it needs. And it never leaves you waiting: if it has not started answering within a few seconds, Deiza answers anyway so the chat is never stuck thinking.',
        'It understands images, screenshots and documents, searches the web when facts may have changed and uses Work’s tools to browse, find photos and deliver presentations and PDFs.',
        live
          ? 'Liquid 5.5 remains available in More models as the previous generation. Liquid 5.1 has been retired: if you had it selected, you now use Liquid 5.5. Liquid 6 is now also the Liquid in Deiza Code and the API.'
          : 'The change will happen automatically. Liquid 5.5 stays in More models as the previous generation and Liquid 5.1 retires: anyone using it moves to Liquid 5.5. Deiza Code and the API keep their current Liquid for now.',
      ],
    },
  };
};

export const NEWS: NewsItem[] = [
  {
    id: 'liquid6', date: '2026-11-08', art: 'drop' as const,
    get upcoming() { return !liquid6Live(); },
    get tag() { return LIQUID6().tag; },
    get title() { return LIQUID6().title; },
    get excerpt() { return LIQUID6().excerpt; },
    get body() { return LIQUID6().body; },
  },
  {
    id: 'solid55', date: '2026-11-07', art: 'drop' as const,
    get upcoming() { return !solid55Live(); },
    tag: SOLID55.tag, title: SOLID55.title, excerpt: SOLID55.excerpt, body: SOLID55.body,
    hero: '/art/solid55-moon.webp',
    mural: { src: '/art/solid55-moon.gif', caption: { es: 'Una luna que crece y mengua sobre la noche violeta: el Solid de siempre, con más luz.', en: 'A moon waxing and waning over a violet night: the Solid you know, with more light.' }, after: 1 },
  },
  ...(gas55Ready() ? [{
    id: 'gas55', date: '2026-10-17', art: 'rose' as const,
    get hero() { return gas55Media().poster; },
    get upcoming() { return !gas55Live(); },
    get tag() { return gas55Live() ? { es: 'Ya disponible', en: 'Available now' } : { es: 'Próximamente', en: 'Coming soon' }; },
    title: { es: 'GAS 5.5. Piensa. Crea. Sigue.', en: 'GAS 5.5. Think. Create. Keep going.' },
    get excerpt() { return gas55Live()
      ? { es: 'GAS 5.5 ya está en el chat y en Deiza Code. Texto, imágenes y esfuerzo ajustable con la cuota de siempre.', en: 'GAS 5.5 is now in chat and Deiza Code. Text, images and adjustable effort with the same quota.' }
      : { es: 'El 18 de octubre llega GAS 5.5 al chat y a Deiza Code. Texto, imágenes y esfuerzo ajustable con la cuota de siempre.', en: 'GAS 5.5 arrives in chat and Deiza Code on October 18. Text, images and adjustable effort with the same quota.' }; },
    get body() { return {
      es: [
        gas55Live()
          ? 'GAS 5.5 ya está disponible. Para resolver una duda, dar forma a una idea y pasar del primer borrador al código.'
          : 'El domingo 18 de octubre de 2026 a las 17:00, hora peninsular española, llega GAS 5.5. Para resolver una duda, dar forma a una idea y pasar del primer borrador al código.',
        'La misma generación en el chat, Deiza Code, el CLI y la API. GAS 5.5 entiende texto e imágenes y utiliza las herramientas de Deiza. Sus 200.000 tokens de contexto dan más espacio a tu proyecto: un 53 % más que Gas 4.5 en Code/API.',
        'Por primera vez en un modelo Gas de Deiza, tú eliges el esfuerzo. Bajo es el valor predeterminado para responder sin razonamiento adicional; los niveles superiores dedican más tiempo a resolver tareas difíciles. Puedes cambiarlo en el chat, Deiza Code y el CLI, o mediante reasoning_effort en la API.',
        'Más capacidades con la misma cuota de Gas 4.5: no suben los precios de los planes ni el multiplicador de uso de Gas. Pedir más esfuerzo puede consumir más tokens y tardar más; eliges cuándo dedicar ese margen.',
        gas55Live()
          ? 'Los alias de Gas ya usan GAS 5.5. Gas 4.5 queda obsoleto y sigue disponible como generación anterior en Más modelos y con su identificador fijo en la API.'
          : 'El cambio se activa automáticamente el domingo 18 de octubre a las 17:00, hora peninsular española. Hasta entonces, GAS 5.5 aparece anunciado y todavía no se puede seleccionar. Desde el estreno, los alias de Gas usan 5.5; Gas 4.5 queda obsoleto y sigue disponible como generación anterior en Más modelos y con su identificador fijo en la API.',
      ],
      en: [
        gas55Live()
          ? 'GAS 5.5 is now available. For answering a question, shaping an idea and taking a first draft into code.'
          : 'GAS 5.5 arrives on Sunday, October 18, 2026 at 17:00 Europe/Madrid. For answering a question, shaping an idea and taking a first draft into code.',
        'The same generation in chat, Deiza Code, the CLI and the API. GAS 5.5 understands text and images and uses Deiza tools. Its 200,000-token context gives your project more room: 53% more than Gas 4.5 in Code/API.',
        'For the first time in a Deiza Gas model, you choose the effort. Low is the default and answers without additional reasoning; higher levels spend more time on difficult tasks. Change it in chat, Deiza Code and the CLI, or through reasoning_effort in the API.',
        'More capabilities with the same Gas 4.5 quota: plan prices and the Gas usage multiplier stay the same. Higher effort can use more tokens and take longer; you choose when to spend that extra room.',
        gas55Live()
          ? 'Gas aliases now use GAS 5.5. Gas 4.5 is deprecated and remains available as the previous generation in More models and through its pinned API identifier.'
          : 'The change activates automatically on Sunday, October 18 at 17:00 Europe/Madrid. Until then, GAS 5.5 is announced and cannot be selected. At launch, Gas aliases use 5.5; Gas 4.5 becomes deprecated and remains available as the previous generation in More models and through its pinned API identifier.',
      ],
    }; },
  } satisfies NewsItem] : []),
  {
    id: 'liquid55', date: '2026-10-09', art: 'drop',
    get upcoming() { return !liquid55Live(); },
    get tag() { return (liquid55Live() ? LIQUID55_LIVE : LIQUID55_PRE).tag; },
    get title() { return (liquid55Live() ? LIQUID55_LIVE : LIQUID55_PRE).title; },
    get excerpt() { return (liquid55Live() ? LIQUID55_LIVE : LIQUID55_PRE).excerpt; },
    get body() { return (liquid55Live() ? LIQUID55_LIVE : LIQUID55_PRE).body; },
    hero: '/art/liquid55.webp',
    mural: { src: '/art/liquid55-mural.webp', caption: { es: 'Mar abierto, luz y profundidad: un horizonte más amplio para Liquid.', en: 'Open sea, light and depth: a wider horizon for Liquid.' }, after: 2 },
  },
  {
    id: 'capu',
    date: '2026-10-01',
    tag: { es: 'Deiza Code', en: 'Deiza Code' },
    title: { es: 'Capu, y ninguna tarea a medias', en: 'Capu, and no more half-finished tasks' },
    excerpt: {
      es: 'Deiza Code estrena mascota: un capullo de rosa hecho bloque que programa contigo. Y cuando el uso se acaba a mitad de una tarea, Deiza ya no corta: la cierra, deja el trabajo estable y te escribe el traspaso.',
      en: 'Deiza Code gets a mascot: a rosebud turned into a block that codes alongside you. And when usage runs out mid-task, Deiza no longer cuts off: it wraps up, leaves the work stable and writes you a handoff.',
    },
    body: {
      es: [
        'Se llama Capu. Es un capullo de rosa reducido a lo mínimo: un bloque granate de ocho píxeles, el pétalo izquierdo más alto que el resto y dos ojos que no son ojos, sino huecos por los que se ve el fondo. Cuando necesita coger algo le brotan dos brazos de hoja. Nada más. Es mono precisamente porque no tiene casi nada.',
        'Vive donde se programa. En la app de escritorio vive de pie sobre la barra de escritura: pasea, hace de las suyas cuando le haces clic y, si subes el esfuerzo a Omnisciente, se transforma en Super Saiyan durante unos segundos. Mientras el agente trabaja, teclea en un portátil lleno de pegatinas mientras Deiza escribe, sopla el café cuando piensa, se echa una lata por el hueco de los pétalos en las sesiones largas, le explica el bug al pato de goma cuando algo falla varias veces, mira la barra de progreso mientras compila y, si todo arde, se sienta a tomarse el café igual. Cuando la tarea termina, florece. En la terminal te recibe al abrir Deiza Code y saluda con /capu.',
        'Con Capu llega un cambio que importa más que la mascota: ninguna tarea se queda a medias por el límite de uso. Si la cuota se acaba mientras Deiza termina una web, un cálculo o un despliegue, sigue con un margen de cortesía. Deja el trabajo en un punto estable, hace el guardado o el despliegue de emergencia si la tarea lo pedía y escribe DEIZA_HANDOFF.md: objetivo, estado, cambios, lo pendiente y un prompt listo para la siguiente sesión o para otra IA. En el chat, la última respuesta llega con su traspaso en Markdown para descargar.',
        'También hemos rehecho cómo se mide el uso. Ahora cuenta lo que de verdad cuesta cada respuesta: el contexto que se envía, el razonamiento y el texto, con descuento para lo que el motor ya tenía en caché. Se acabaron los mensajes que no contaban y las conversaciones enteras que movían la barra un 2 %. A cambio, las ventanas son mucho más grandes: Friend da para una tarde larga programando y Signet para casi tres veces eso, con un tope semanal para que dure toda la semana.',
        'Y el contexto se ve. En Deiza Code para escritorio hay un indicador junto al compositor con los tokens reales de la sesión y la ventana del modelo, y la barra de uso avisa al 85 %, marca el margen de cortesía y enseña la semana.',
        'Todo está disponible desde hoy: en la web, en Deiza Code 2.3 para la terminal y en la app de escritorio, que se actualiza sola.',
      ],
      en: [
        'Its name is Capu. It is a rosebud reduced to the bare minimum: an eight-pixel garnet block, the left petal taller than the rest, and two eyes that are not eyes but holes you can see the background through. When it needs to hold something, two leaf arms sprout. That is all. It is cute precisely because it has almost nothing.',
        'It lives where the coding happens. In the desktop app it stands on top of the input bar: it strolls around, pulls one of its tricks when you click it and, at the highest effort, turns Super Saiyan for a few seconds. While the agent works, it types on a sticker-covered laptop while Deiza writes, blows on its coffee while it thinks, pours a can through the gap between its petals in long sessions, explains the bug to the rubber duck when something fails a few times, watches the progress bar while things compile and, if everything is on fire, sits down with its coffee anyway. When the task is done, it blooms. In the terminal it greets you when Deiza Code opens and says hello with /capu.',
        'Capu arrives with a change that matters more than the mascot: no task is left half-done because of the usage limit. If the quota runs out while Deiza is finishing a website, a calculation or a deploy, it keeps going with a courtesy margin. It brings the work to a stable point, runs the emergency save or deploy if the task called for it, and writes DEIZA_HANDOFF.md: goal, state, changes, what is left and a prompt ready for the next session or another AI. In chat, the last answer comes with its Markdown handoff to download.',
        'We also rebuilt how usage is measured. It now counts what each answer really costs: the context that is sent, the reasoning and the text, with a discount for what the engine already had cached. No more messages that did not count, or whole conversations that moved the bar by 2 %. In exchange, the windows are much larger: Friend covers a long afternoon of coding and Signet almost three times that, with a weekly cap so it lasts the whole week.',
        'And the context is visible. In Deiza Code for desktop there is an indicator next to the composer with the session\'s real tokens and the model\'s window, and the usage bar warns at 85 %, shows the courtesy margin and the week.',
        'Everything is available today: on the web, in Deiza Code 2.3 for the terminal and in the desktop app, which updates itself.',
      ],
    },
    art: 'code',
    hero: '/art/capu-hero.svg',
    mural: {
      src: '/art/capu-mural.svg',
      caption: { es: 'Capu programando, con su café, con el pato de goma, concentrado y en llamas pero tranquilo.', en: 'Capu coding, with its coffee, with the rubber duck, focused, and on fire but calm.' },
      after: 1,
    },
  },
  {
    id: 'solid-5',
    date: '2026-09-25',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'Solid 5: tallado para pensar', en: 'Solid 5: carved to think' },
    excerpt: {
      es: 'El modelo más capaz que ha hecho Deiza. Metódico y preciso, para programar, investigar y resolver lo difícil. Llega hoy al chat y a Deiza Code, junto a Liquid 5.1 y un Gas más rápido que nunca.',
      en: 'The most capable model Deiza has ever made. Methodical and precise, for coding, research and the hard problems. Available today in chat and Deiza Code, alongside Liquid 5.1 and a faster-than-ever Gas.',
    },
    body: {
      es: [
        'Solid siempre fue el modelo al que acudir cuando algo importa de verdad. Solid 5 lleva esa idea hasta el final: antes de escribir una línea entiende el problema entero, qué se pide, qué restricciones hay y qué podría salir mal, y solo entonces responde. No rellena, no adorna y no da nada por supuesto.',
        'Donde más se nota es programando. Solid 5 lee el código con atención, busca la causa real en lugar del síntoma y entrega cambios completos a la primera, señalando los casos límite y cómo comprobarlos. En Deiza Code planifica antes de tocar ningún archivo, usa las herramientas del agente con criterio y revisa su propio trabajo antes de darlo por terminado.',
        'Investiga como lo haría una persona rigurosa. Cuando un dato puede haber cambiado, lo busca; cuando las fuentes no coinciden, las contrasta; y siempre separa lo verificado de lo que es una estimación. Verás cada búsqueda mientras ocurre y las fuentes quedan enlazadas bajo la respuesta.',
        'También ve. Puedes darle capturas, diagramas, fotos de una pizarra o una interfaz rota, y razona sobre ellas igual que sobre el texto.',
        'Con Solid 5 renovamos toda la gama. Liquid pasa a la 5.1 y sigue siendo el modelo para casi todo. Gas estrena motor en Deiza Code y responde varias veces más rápido que antes, ideal para cambios pequeños e iteraciones rápidas. Y Vainilla se retira: quien lo tuviera elegido pasa automáticamente a Gas.',
        'Solid 5 está disponible desde hoy en el chat y en Deiza Code para los planes Friend y Signet. Y si en algún momento hay mucha demanda, el respaldo por cadena hace que Deiza siga respondiendo.',
      ],
      en: [
        'Solid was always the model to reach for when something really matters. Solid 5 takes that idea all the way: before writing a line it understands the whole problem, what is being asked, what the constraints are and what could go wrong, and only then answers. No padding, no ornament, nothing taken for granted.',
        'It shows most in programming. Solid 5 reads the code carefully, looks for the actual cause rather than the symptom and delivers complete changes the first time, pointing out edge cases and how to check them. In Deiza Code it plans before touching any file, uses the agent\'s tools with judgement and reviews its own work before calling it done.',
        'It researches the way a rigorous person would. When a fact may have changed, it looks it up; when sources disagree, it cross-checks them; and it always separates what is verified from what is an estimate. You see each search as it happens, and sources stay linked under the answer.',
        'It sees, too. Give it screenshots, diagrams, a photo of a whiteboard or a broken interface, and it reasons about them just as it does about text.',
        'With Solid 5 we are renewing the whole lineup. Liquid moves to 5.1 and remains the model for almost everything. Gas gets a new engine in Deiza Code and answers several times faster than before, ideal for small changes and quick iterations. And Vainilla is retired: anyone who had it selected moves to Gas automatically.',
        'Solid 5 is available from today in chat and Deiza Code on the Friend and Signet plans. And if demand ever spikes, chain fallback keeps Deiza answering.',
      ],
    },
    art: 'rose',
    hero: '/art/solid5.webp',
    mural: {
      src: '/art/solid5-mural.webp',
      caption: { es: 'De lo líquido a lo sólido: la rosa de Deiza, tallada en piedra.', en: 'From liquid to solid: the Deiza rose, carved in stone.' },
      after: 2,
    },
  },
  {
    id: 'deiza-escritorio',
    date: '2026-09-22',
    tag: { es: 'App de escritorio', en: 'Desktop app' },
    title: {
      es: 'Deiza para escritorio: el workspace y Deiza Code en una sola app',
      en: 'Deiza for desktop: the workspace and Deiza Code in one app',
    },
    excerpt: {
      es: 'Llega la app de Deiza para macOS y Windows. Un clic cambia entre Chat, con todo el workspace, y Code, donde el agente trabaja en las carpetas de tu equipo sin abrir una terminal.',
      en: 'The Deiza app arrives on macOS and Windows. One click switches between Chat, with the whole workspace, and Code, where the agent works in your computer\'s folders without opening a terminal.',
    },
    body: {
      es: [
        'Dos modos, una ventana. Arriba a la izquierda tienes un selector entre Chat y Code. Chat es el workspace de siempre, con todas sus funciones: artefactos, presentaciones, PDF y Word con diseño, búsqueda, imagen, vídeo y dictado por voz. Se actualiza solo, así que siempre está al día con la web.',
        'Code sin terminal. Eliges una carpeta y Deiza Code lee el proyecto, escribe archivos, ejecuta comandos y comprueba su trabajo con el motor Deiza Omniscient. Cada cambio aparece con su diff y cada comando con su salida en directo. Las páginas que crea se ven en la vista previa del panel lateral, y un botón revierte los archivos de la última respuesta si no te convence.',
        'Tres formas de trabajar. Build hace la tarea de principio a fin. Copilot te enseña cada cambio y cada comando antes de aplicarlo. Plan solo lee el proyecto y te propone el plan. Fuera de la carpeta del proyecto el agente siempre pide permiso, y nunca ejecuta comandos que destruirían el sistema.',
        'Hecha para el escritorio. Inicias sesión una vez dentro de la app, con el mismo código por email de siempre, y sirve para los dos modos. Las descargas van directas a tu carpeta, recibes avisos del sistema cuando Code termina una tarea larga y un atajo global (⌥⌘Espacio en Mac, Ctrl+Alt+Espacio en Windows) abre Deiza desde cualquier sitio.',
        'Disponible ya en deiza.org/desktop para Mac con Apple Silicon o Intel y para Windows 10 y 11. El chat funciona con cualquier cuenta; Code está incluido en los planes Friend y Signet.',
        'Y un arreglo que pedíais: el dictado por voz ahora transcribe mientras hablas. Al pulsar «Listo» solo queda el último fragmento, así que el texto aparece en un par de segundos aunque hayas hablado varios minutos. También funciona ya en Chrome y Edge, donde el micrófono estaba bloqueado.',
      ],
      en: [
        'Two modes, one window. At the top left there is a switch between Chat and Code. Chat is the workspace you know, with every feature: artifacts, decks, designed PDF and Word files, search, images, video and voice dictation. It updates itself, so it always matches the web.',
        'Code without a terminal. Pick a folder and Deiza Code reads the project, writes files, runs commands and checks its work with the Deiza Omniscient engine. Every change shows up with its diff and every command with its live output. The pages it builds render in the side panel preview, and a button reverts the files of the last answer if you do not like it.',
        'Three ways to work. Build does the task end to end. Copilot shows you every change and command before applying it. Plan only reads the project and proposes the plan. Outside the project folder the agent always asks first, and it never runs commands that would destroy the system.',
        'Made for the desktop. You sign in once inside the app, with the usual email code, and it works for both modes. Downloads go straight to your folder, you get a system notification when Code finishes a long task, and a global shortcut (⌥⌘Space on Mac, Ctrl+Alt+Space on Windows) opens Deiza from anywhere.',
        'Available now at deiza.org/desktop for Macs with Apple Silicon or Intel and for Windows 10 and 11. Chat works with any account; Code is included in the Friend and Signet plans.',
        'And a fix you asked for: voice dictation now transcribes while you speak. When you press "Done" only the last piece is left, so the text appears in a couple of seconds even after several minutes of talking. It also works in Chrome and Edge now, where the microphone was blocked.',
      ],
    },
    art: 'code',
    hero: '/art/desktop.webp',
  },
  {
    id: 'deiza-code-omniscient',
    date: '2026-09-19',
    tag: { es: 'Terminal & IA', en: 'Terminal & AI' },
    title: { 
      es: 'Deiza Code: agente autónomo en tu terminal y nuevo motor Deiza Omniscient', 
      en: 'Deiza Code: autonomous terminal agent and new Deiza Omniscient engine' 
    },
    excerpt: {
      es: 'Llega Deiza Code para macOS, Linux y Windows. Estrena en exclusiva el motor Deiza Omniscient (Liquid 5), alojado en la infraestructura dedicada de Deiza para programación autónoma de alta velocidad, diffs quirúrgicos en vivo y ejecución de tests.',
      en: 'Introducing Deiza Code for macOS, Linux, and Windows. Featuring the exclusive Deiza Omniscient model (Liquid 5) running on Deiza\'s dedicated infrastructure for high-velocity autonomous coding, surgical diffs, and test suites.'
    },
    body: {
      es: [
        'Un agente de desarrollo en tu consola. Deiza Code traslada el poder agéntico de Deiza directamente a tu terminal. Lee archivos locales, realiza modificaciones quirúrgicas mostrando diffs visuales en verde y rojo, ejecuta comandos en bash de forma segura y automatiza tareas complejas en tus repositorios de código.',
        'Motor exclusivo Deiza Omniscient (Liquid 5). A diferencia de los modelos conversacionales habituales, Deiza Code estrena en exclusiva Deiza Omniscient, basado en la arquitectura Liquid 5 y desplegado en la infraestructura dedicada de Deiza. Esta infraestructura garantiza cero tiempos de espera, latencia mínima y potencia extrema enfocada en ingeniería de software.',
        'Modos Build y Plan. Trabaja a tu ritmo: en modo Plan, el agente inspecciona tu arquitectura, analiza dependencias y te propone un plan de implementación detallado sin alterar archivos; en modo Build, ejecuta las herramientas y realiza los cambios de forma autónoma.',
        'Instalación en un solo comando y login por navegador. Disponible para macOS, Linux y Windows mediante scripts universales limpios, o a través de un prompt directo para agentes de IA. Inicia sesión en un clic con tu cuenta de Deiza vinculando tus créditos de uso y ventana de 5 horas. Disponible en exclusiva para planes de pago (Friend y Signet).',
        'Cero lock-in. El CLI es completamente universal: además de conectarse de forma nativa a Deiza, puedes reciclarlo con cualquier endpoint compatible con OpenAI (Ollama, vLLM, DeepSeek o LocalAI).'
      ],
      en: [
        'An autonomous coding agent in your terminal. Deiza Code brings the full agentic capabilities of Deiza directly to your command line. It inspects local codebases, performs surgical edits with live unified visual diffs, executes shell commands with security guards, and automates full engineering workflows.',
        'Exclusive Deiza Omniscient (Liquid 5) Engine. Unlike standard conversational chatbots, Deiza Code introduces Deiza Omniscient, powered by Liquid 5 on Deiza\'s dedicated high-compute infrastructure for instant response times and deep autonomous reasoning.',
        'Build and Plan Modes. In Plan mode, the agent explores your repository and produces architectural blueprints without modifying code. In Build mode, it autonomously executes tools and validates tests.',
        'One-command install and browser login. Ready for macOS, Linux, and Windows with clean install scripts. Seamless 1-click browser authentication with your Deiza account quota and rolling 5h window. Exclusive to paid subscribers (Friend and Signet).',
        'Zero lock-in. 100% recyclable with any OpenAI-compatible provider (Ollama, vLLM, DeepSeek, LocalAI).'
      ]
    },
    art: 'code'
  },
  {
    id: 'entregables-en-el-chat',
    date: '2026-09-17',
    tag: { es: 'Plataforma', en: 'Platform' },
    title: { es: 'Todo en el chat: presentaciones, vídeo y documentos con diseño', en: 'Everything in the chat: decks, video and designed documents' },
    excerpt: {
      es: 'Los PowerPoint se ven diapositiva a diapositiva sin salir del chat, el vídeo se genera en la propia conversación, y los PDF y Word estrenan temas, portadas y fotos. Deiza Design se integra en el Workspace.',
      en: 'PowerPoints show slide by slide without leaving the chat, video is generated inside the conversation, and PDFs and Word files get themes, covers and photos. Deiza Design merges into the Workspace.',
    },
    body: {
      es: [
        'Presentaciones dentro del chat. Cuando pides un PowerPoint, Deiza compone la presentación con un tema propio (editorial, suizo, noir, océano, bosque, atardecer, medianoche o minimal), portada, secciones, diapositivas de cifra, comparativas a dos columnas y citas. Ahora la ves diapositiva a diapositiva en la conversación, con miniaturas y pantalla completa, y descargas el .pptx cuando quieras. Puedes pedirla en cualquier momento de un chat, no solo al empezar, y decir «cambia la diapositiva 3» o «ponle otro tema» para que edite la misma presentación.',
        'PDF y Word con diseño. Se acabaron los documentos grises: cada PDF elige un tema tipográfico y de color según el contenido, con portada, tablas con estilo, citas destacadas y fotos incrustadas, tanto las que adjuntes tú como las que Deiza encuentre en la web. Los .docx llevan la misma familia de estilos, con imágenes y tablas reales. Para diseños muy concretos (un póster, un currículum, un menú, una factura) Deiza maqueta el PDF con total libertad, como una página web, y se imprime tal cual.',
        'Vídeo en la conversación. Pide «hazme un vídeo de...» o «un reel vertical de...» y DZ-Motion lo genera ahí mismo; aparece reproducible en el chat y se descarga en un toque. Con esto, Deiza Design deja de ser una página aparte: imagen, vídeo y documentos se piden donde ya estás trabajando. Disponible en los planes de pago.',
        'Sigue trabajando sobre lo que ya tienes. Cuando pides cambiar una web, un PDF o un documento anterior, Deiza parte de esa versión y entrega la completa actualizada, conservando lo que no has pedido tocar. Ya no hay que rehacer nada desde cero ni volver a pegarlo.',
        'Decisiones rápidas. Muy de vez en cuando, cuando una respuesta tuya cambia de verdad el resultado (cuántas personas viajan, para quién es una web, con qué tono), Deiza te lo pregunta con opciones que puedes tocar, o escribes lo tuyo. Nunca para cosas sencillas: en la duda, hace lo razonable.',
        'Y una corrección pendiente: las tablas anchas ya se desplazan lateralmente sin volver al principio.',
      ],
      en: [
        'Presentations inside the chat. When you ask for a PowerPoint, Deiza composes the deck with its own theme (editorial, swiss, noir, ocean, forest, sunset, midnight or minimal), a cover, sections, big-number slides, two-column comparisons and quotes. You now see it slide by slide in the conversation, with thumbnails and fullscreen, and download the .pptx whenever you want. Ask for it at any point in a chat, not just at the start, and say "change slide 3" or "try another theme" to edit the same deck.',
        'Designed PDF and Word files. No more grey documents: every PDF picks a typographic and colour theme to match its content, with a cover, styled tables, pull quotes and embedded photos, both the ones you attach and the ones Deiza finds on the web. .docx files share the same family of styles, with real images and tables. For very specific designs (a poster, a resume, a menu, an invoice) Deiza lays the PDF out with full freedom, like a web page, and prints it as is.',
        'Video in the conversation. Ask "make me a video of..." or "a vertical reel of..." and DZ-Motion generates it right there; it plays inline in the chat and downloads in one tap. With this, Deiza Design is no longer a separate page: image, video and documents are requested where you already work. Available on paid plans.',
        'Keep building on what you have. When you ask to change a previous web page, PDF or document, Deiza starts from that version and delivers the complete updated one, keeping what you did not ask to touch. Nothing needs rebuilding from scratch or pasting again.',
        'Quick decisions. Very occasionally, when your answer truly changes the result (how many people travel, who a website is for, which tone), Deiza asks with tappable options, or you write your own. Never for simple things: when in doubt, it does the reasonable thing.',
        'And a pending fix: wide tables now scroll sideways without jumping back to the start.',
      ],
    },
    art: 'layers',
  },
  {
    id: 'liquid-5',
    date: '2026-09-11',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'Liquid 5: la nueva generación de Deiza', en: 'Liquid 5: Deiza’s new generation' },
    excerpt: {
      es: 'Más inteligente, más rápido y con búsqueda web metódica. Llega junto a una interfaz renovada y, por primera vez, un modelo de Deiza ha colaborado en la programación de su propia plataforma.',
      en: 'Smarter, faster, with methodical web search. It ships with a refreshed interface and, for the first time, a Deiza model helped program its own platform.',
    },
    body: {
      es: [
        'Liquid 5 es el modelo con el que trabajarás casi siempre. Mantiene el equilibrio de Liquid —rápido, versátil, agéntico— y sube el listón en razonamiento, escritura y análisis de documentos largos: 1 millón de tokens de contexto (unas 1.500 páginas) y hasta 64.000 tokens de salida en una sola respuesta.',
        'En velocidad marca un antes y un después: cerca de 300 tokens por segundo, la salida más rápida medida por evaluadores independientes en su categoría, y respuestas que empiezan en torno a un segundo en conversación normal. Cuando la tarea es compleja, Liquid 5 piensa más antes de contestar; cuando es sencilla, responde al instante.',
        'La búsqueda web ahora es metódica: identifica qué hay que verificar, consulta varias fuentes, las contrasta y responde con fechas. Verás cada búsqueda mientras ocurre, y las fuentes quedan enlazadas bajo la respuesta.',
        'Respaldo por cadena: si un modelo no responde, Deiza prueba automáticamente con versiones anteriores de la misma familia (Liquid 5 → Liquid 4.5) sin que tengas que hacer nada. Puedes desactivarlo en Ajustes.',
        'Y una novedad que nos hace especial ilusión: por primera vez, un modelo de Deiza ha colaborado en la programación de su propia plataforma e interfaz. Gran parte de lo que estrenas hoy —el nuevo composer, la lectura en voz alta, el dictado con detección de idioma, las Skills— se construyó en esa colaboración.',
        'Liquid 4.5 sigue disponible en «Más modelos» para quien prefiera su estilo. Gas 4.5 y Solid 4.6 no cambian.',
      ],
      en: [
        'Liquid 5 is the model you will use most of the time. It keeps Liquid’s balance — fast, versatile, agentic — and raises the bar on reasoning, writing and long-document analysis: a 1-million-token context (about 1,500 pages) and up to 64,000 output tokens in a single answer.',
        'On speed it is a step change: close to 300 tokens per second, the fastest output measured by independent evaluators in its class, with answers starting around one second in normal conversation. When a task is complex, Liquid 5 thinks longer before answering; when it is simple, it answers instantly.',
        'Web search is now methodical: it identifies what needs verification, consults several sources, cross-checks them and answers with dates. You see each search as it happens, and sources stay linked under the answer.',
        'Chain fallback: if a model does not answer, Deiza automatically tries previous versions of the same family (Liquid 5 → Liquid 4.5) without you doing anything. You can turn it off in Settings.',
        'And something we are especially proud of: for the first time, a Deiza model helped program its own platform and interface. Much of what you are trying today — the new composer, read-aloud, dictation with language detection, Skills — was built in that collaboration.',
        'Liquid 4.5 stays available under “More models” for those who prefer its style. Gas 4.5 and Solid 4.6 are unchanged.',
      ],
    },
    art: 'drop',
    hero: '/art/liquid5.webp',
  },
  {
    id: 'voice',
    date: '2026-09-11',
    tag: { es: 'Motor de voz', en: 'Voice engine' },
    title: { es: 'Deiza aprende a escuchar y a hablar', en: 'Deiza learns to listen and speak' },
    excerpt: {
      es: 'Nuevo motor de voz. Dicta en el idioma que quieras —o mezclando varios— y escucha las respuestas con una voz cálida y natural.',
      en: 'A new voice engine. Dictate in any language — or mix several — and listen to answers in a warm, natural voice.',
    },
    body: {
      es: [
        'El nuevo motor de voz sustituye al dictado del navegador. Ya no tienes que elegir idioma: reconoce el que hablas, respeta la puntuación y entiende cuando cambias de español a inglés a mitad de frase. Funciona igual en la web, en iPhone y en Android, con una onda de audio en vivo mientras grabas.',
        'También lee las respuestas en voz alta: pulsa «Escuchar» bajo cualquier mensaje. La voz es natural y conversacional, empieza a sonar en segundos y el texto se limpia antes de leerlo (sin leer código ni símbolos de formato).',
        'El motor de voz llega con Liquid 5 y forma parte de la misma actualización de interfaz.',
      ],
      en: [
        'The new voice engine replaces browser dictation. You no longer pick a language: it recognises the one you speak, keeps punctuation and understands when you switch from Spanish to English mid-sentence. It works the same on web, iPhone and Android, with a live waveform while you record.',
        'It also reads answers aloud: tap “Listen” under any message. The voice is natural and conversational, starts within seconds, and the text is cleaned before reading (no code or formatting symbols read out).',
        'The voice engine ships with Liquid 5 as part of the same interface update.',
      ],
    },
    art: 'chat',
  },
  {
    id: 'skills',
    date: '2026-09-11',
    tag: { es: 'Plataforma', en: 'Platform' },
    title: { es: 'Skills: enseña a Deiza cómo trabajas', en: 'Skills: teach Deiza how you work' },
    excerpt: {
      es: 'Importa un archivo Markdown con instrucciones, dale un nombre y actívalo: Deiza lo aplica cuando la tarea encaja.',
      en: 'Import a Markdown file with instructions, name it and switch it on: Deiza applies it when the task fits.',
    },
    body: {
      es: [
        'Una skill es un archivo Markdown con instrucciones: cómo quieres que Deiza escriba tus informes, el estilo de tus emails, las reglas de tu equipo… Cuando lo que pides encaja con su contenido, Deiza sigue esas instrucciones sin que tengas que repetirlas cada vez.',
        'Se gestionan en Ajustes → Skills: importa el .md (o pega el texto), ponle nombre y actívala o desactívala con un toque. Igual que las skills de los asistentes que más te gustan, pero dentro de Deiza.',
      ],
      en: [
        'A skill is a Markdown file with instructions: how you want Deiza to write your reports, your email style, your team’s rules… When your request matches its content, Deiza follows those instructions without you repeating them every time.',
        'Manage them in Settings → Skills: import the .md (or paste the text), name it and switch it on or off with a tap.',
      ],
    },
    art: 'chat',
  },
  {
    id: 'dz-code',
    date: '2026-09-11',
    tag: { es: 'Próximamente', en: 'Coming soon' },
    title: { es: 'DZ-Code, pronto', en: 'DZ-Code, coming soon' },
    excerpt: {
      es: 'Un modelo de Deiza especializado en programación, pensado para proyectos completos y no solo fragmentos.',
      en: 'A Deiza model specialised in programming, built for whole projects rather than snippets.',
    },
    body: {
      es: [
        'DZ-Code está en fase final de pruebas. Entiende repositorios completos, propone cambios coherentes entre archivos y explica solo lo que no es evidente. Llegará al chat y a la API en cuanto termine la fase de pruebas.',
      ],
      en: [
        'DZ-Code is in its final testing phase. It understands whole repositories, proposes coherent multi-file changes and explains only what is not obvious. It lands in chat and the API once testing wraps up.',
      ],
    },
    art: 'code',
    upcoming: true,
  },
  {
    id: 'june-update',
    date: '2026-06-12',
    tag: { es: 'Arquitectura', en: 'Architecture' },
    title: { es: 'Update de junio: DZ-9 se convierte en Liquid 1 y nacen Solid y Gas', en: 'June update: DZ-9 becomes Liquid 1; Solid and Gas are born' },
    excerpt: {
      es: 'Deiza deja de ser un único modelo y pasa a una arquitectura multicapa: Gas para lo instantáneo, Liquid para casi todo, Solid para pensar largo.',
      en: 'Deiza stops being a single model and moves to a multilayer architecture: Gas for instant, Liquid for almost everything, Solid for long thinking.',
    },
    body: {
      es: [
        'Con la actualización de junio, DZ-9 —nuestro modelo más completo hasta entonces— se convirtió en Deiza Liquid 1, el centro de la nueva arquitectura. A su lado nacieron Deiza Gas, pensado para respuestas instantáneas, y Deiza Solid, que dedica más tiempo a razonar antes de contestar.',
        'La idea es sencilla: que cada pregunta la responda el nivel adecuado. Tú eliges el modelo en el composer y Deiza se encarga del resto. Esa misma actualización trajo Proyectos, generación de imágenes en el chat y el rediseño oscuro de la interfaz.',
      ],
      en: [
        'With the June update, DZ-9 — our most complete model until then — became Deiza Liquid 1, the centre of the new architecture. Beside it, Deiza Gas was born for instant answers, and Deiza Solid, which spends more time reasoning before replying.',
        'The idea is simple: each question is answered by the right layer. You pick the model in the composer and Deiza handles the rest. That same update brought Projects, in-chat image generation and the dark redesign of the interface.',
      ],
    },
    art: 'layers',
  },
  {
    id: 'dz-image-2',
    date: '2026-03-18',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ-Image 2', en: 'DZ-Image 2' },
    excerpt: {
      es: 'Edición de fotos con lenguaje natural: cambia la camisa, el fondo o la luz sin salir del chat.',
      en: 'Photo editing in natural language: change the shirt, the background or the light without leaving the chat.',
    },
    body: {
      es: [
        'DZ-Image 2 añade edición sobre tus propias fotos. Adjunta una imagen, describe el cambio y Deiza la devuelve editada manteniendo lo que no has pedido tocar. También mejora la coherencia de texto dentro de las imágenes y los retratos.',
      ],
      en: [
        'DZ-Image 2 adds editing on your own photos. Attach an image, describe the change and Deiza returns it edited while keeping what you did not ask to touch. Text inside images and portraits also get more consistent.',
      ],
    },
    art: 'image',
  },
  {
    id: 'dz-8',
    date: '2026-01-22',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ-8', en: 'DZ-8' },
    excerpt: {
      es: 'Documentos largos, PDFs y Word generados desde el chat, y el primer modo agente.',
      en: 'Long documents, PDFs and Word generated from chat, and the first agent mode.',
    },
    body: {
      es: [
        'DZ-8 fue el primer modelo de Deiza capaz de entregar archivos reales: informes en PDF, documentos Word, proyectos ZIP y páginas web renderizadas en vivo dentro del panel de artefactos. Con él llegó también el modo agente para tareas de varios pasos.',
      ],
      en: [
        'DZ-8 was the first Deiza model able to deliver real files: PDF reports, Word documents, ZIP projects and web pages rendered live inside the artifact panel. Agent mode for multi-step tasks arrived with it.',
      ],
    },
    art: 'chat',
  },
  {
    id: 'dz-image',
    date: '2025-11-06',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ-Image: Deiza aprende a dibujar', en: 'DZ-Image: Deiza learns to draw' },
    excerpt: {
      es: 'Generación de imágenes integrada en la conversación. Pide una ilustración, un logo o un cartel y aparece en el chat.',
      en: 'Image generation built into the conversation. Ask for an illustration, a logo or a poster and it appears in chat.',
    },
    body: {
      es: [
        'DZ-Image trajo la generación de imágenes al chat de Deiza: ilustraciones, logotipos, carteles y mockups a partir de una descripción, con descarga directa y sin marcas de agua. Fue el primer modelo de Deiza fuera del texto.',
      ],
      en: [
        'DZ-Image brought image generation to Deiza’s chat: illustrations, logos, posters and mockups from a description, with direct download and no watermarks. It was Deiza’s first model beyond text.',
      ],
    },
    art: 'image',
  },
  {
    id: 'dz-omniscient',
    date: '2025-09-15',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ Omniscient', en: 'DZ Omniscient' },
    excerpt: {
      es: 'Búsqueda en internet en tiempo real con fuentes citadas. Deiza deja de tener fecha de caducidad.',
      en: 'Real-time internet search with cited sources. Deiza no longer has an expiry date.',
    },
    body: {
      es: [
        'DZ Omniscient conectó Deiza con la web: noticias, precios, versiones, resultados… todo con fuentes visibles bajo cada respuesta. Fue la base del método de investigación que hoy usa Liquid 5.',
      ],
      en: [
        'DZ Omniscient connected Deiza to the web: news, prices, versions, results… all with visible sources under each answer. It was the basis of the research method Liquid 5 uses today.',
      ],
    },
    art: 'eye',
  },
  {
    id: 'dz-6',
    date: '2025-06-24',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ-6 y DZ-6 Pro', en: 'DZ-6 and DZ-6 Pro' },
    excerpt: {
      es: 'Dos velocidades por primera vez: DZ-6 para el día a día y DZ-6 Pro para razonar más.',
      en: 'Two speeds for the first time: DZ-6 for everyday use and DZ-6 Pro for deeper reasoning.',
    },
    body: {
      es: [
        'Con DZ-6 estrenamos la idea de niveles: un modelo ágil para la mayoría de preguntas y una versión Pro que dedica más cómputo a los problemas difíciles. Esa semilla se convertiría un año después en la arquitectura Gas · Liquid · Solid.',
      ],
      en: [
        'With DZ-6 we introduced the idea of tiers: an agile model for most questions and a Pro version that spends more compute on hard problems. That seed would become the Gas · Liquid · Solid architecture a year later.',
      ],
    },
    art: 'layers',
  },
  {
    id: 'dz-5h',
    date: '2025-04-10',
    tag: { es: 'Modelo', en: 'Model' },
    title: { es: 'DZ-5H', en: 'DZ-5H' },
    excerpt: {
      es: 'Conversaciones más largas, memoria dentro del chat y análisis de archivos subidos.',
      en: 'Longer conversations, in-chat memory and analysis of uploaded files.',
    },
    body: {
      es: [
        'DZ-5H amplió el contexto y añadió la lectura de PDFs y archivos de texto. Fue también el primer modelo que soportó varios idiomas de forma nativa en la plataforma.',
      ],
      en: [
        'DZ-5H expanded the context and added reading of PDFs and text files. It was also the first model to support multiple languages natively on the platform.',
      ],
    },
    art: 'search',
  },
  {
    id: 'dz-4f',
    date: '2025-02-18',
    tag: { es: 'Origen', en: 'Origin' },
    title: { es: 'DZ-4F: donde empezó todo', en: 'DZ-4F: where it all began' },
    excerpt: {
      es: 'El primer modelo de Deiza. Un asistente rápido, en español, hecho por un ingeniero valenciano que quería una IA que se sintiera propia.',
      en: 'Deiza’s first model. A fast assistant, in Spanish, made by a Valencian engineer who wanted an AI that felt like his own.',
    },
    body: {
      es: [
        'DZ-4F fue el primer modelo que llevó el nombre de Deiza. Pequeño, rápido y pensado para el español desde el primer día. No sabía generar imágenes ni buscar en internet, pero ya tenía lo esencial: una forma de conversar clara, directa y sin adornos.',
        'Todo lo que ha venido después —DZ-5H, DZ-6, Omniscient, DZ-8, DZ-9 y la arquitectura multicapa— nace de aquella primera versión.',
      ],
      en: [
        'DZ-4F was the first model to carry the Deiza name. Small, fast and designed for Spanish from day one. It could not generate images or search the web, but it already had the essentials: a clear, direct, unadorned way of conversing.',
        'Everything that came after — DZ-5H, DZ-6, Omniscient, DZ-8, DZ-9 and the multilayer architecture — grows from that first version.',
      ],
    },
    art: 'rose',
  },
];
