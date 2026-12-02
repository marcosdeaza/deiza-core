import { gasName, gas55Live, useGas55Live } from '@/lib/gas55Launch';
import TrialOffer from '@/components/deiza/TrialOffer';
import { useState, useEffect, useLayoutEffect, useRef, useCallback, useMemo, Fragment } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { motion, AnimatePresence, useMotionValue, useTransform, animate as motionAnimate } from 'framer-motion';
import { useAuth } from '@/contexts/AuthContext';
import { useLanguage } from '@/contexts/LanguageContext';
import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels';
import NameSetupDialog from '@/components/deiza/NameSetupDialog';

import { api, Chat, Project, authHeaders, apiErrorMessage } from '@/services/api';
import { isNative, shareText, haptic as nativeHaptic } from '@/lib/native';
import ProjectPanel from '@/components/deiza/ProjectPanel';
import logo from '@/assets/logo.webp';

const MOBILE_SIDEBAR_W = 292; // px — sidebar width on mobile

// Extract an artifact spec from a stored message's content (```artifact ... ```).
// Used when reloading old messages where msg.artifact wasn't persisted.
function _extractArtifactFromContent(content: string): { name: string; type: string; content: string } | null {
  return extractArtifact(content || '');
}
import ChatMessage from '@/components/deiza/ChatMessage';
import { extractArtifact, findArtifactBlock, parseArtifactSpec } from '@/lib/artifactBlock';
import ChatInput from '@/components/deiza/ChatInput';
import ArtifactPanel from '@/components/deiza/ArtifactPanel';
import WorkTrace from '@/components/deiza/WorkTrace';
import WorkPanel from '@/components/deiza/WorkPanel';
import { hasLocalBrowser } from '@/services/api';
import { ProjectMenu, type ChatMode } from '@/components/deiza/BarMenu';
import type { Effort } from '@/components/deiza/ModelSelector';
import { applyWorkEvent, workFromMeta, type WorkState, type WorkShot } from '@/lib/workTypes';
import { workSendOptions, type WorkSendOptions } from '@/lib/workBridge';
import AmbientRose from '@/components/deiza/AmbientRose';
import DeizaLoader from '@/components/deiza/DeizaLoader';
import { toast } from 'sonner';
import { LogOut, Plus, Trash2, MessageSquare, PanelLeftOpen, PanelLeftClose, Pencil, Check, X, Moon, Sun, Sparkles, Loader2, Settings, FolderOpen, Folder, Pin, PinOff, Share2, Palette, Search, Code2, ArrowDown, BookOpen, MonitorDown, MonitorPlay } from 'lucide-react';
import ActionSheet from '@/components/deiza/ActionSheet';
import ConfirmDialog from '@/components/deiza/ConfirmDialog';
import SidebarContent from '@/components/deiza/SidebarContent';
import AnnouncementModal, { announcementSeen, markAnnouncementSeen } from '@/components/deiza/AnnouncementModal';
import Gas55Modal, { gas55Seen, markGas55Seen } from '@/components/deiza/Gas55Modal';
import Liquid55Modal, { liquid55Seen, markLiquid55Seen } from '@/components/deiza/Liquid55Modal';
import Solid55Modal, { solid55Seen, markSolid55Seen } from '@/components/deiza/Solid55Modal';
import { liquidName, legacyLiquidName, useLiquid55Live, solidName, useSolid55Live } from '@/lib/launch';
import CapuSprite from '@/components/deiza/CapuSprite';
import { desktopBridge, isDesktopApp } from '@/lib/desktop';
import { type ModelKey } from '@/components/deiza/ModelSelector';
import { useKeyboardAvoid } from '@/hooks/useKeyboardAvoid';
import { useHaptics } from '@/hooks/useHaptics';
import { syncMemoryFromServer, extractAndStoreMemory } from '@/lib/memory';
import { countdownLabel } from '@/lib/usageReset';
import { useMessageQueue, type QueuedTurn } from '@/hooks/useMessageQueue';
import { launchIntent } from '@/lib/launchIntent';

const API_URL = import.meta.env.VITE_API_URL ?? '';

interface Message {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  artifact?: { name: string; type: string; content?: string };
  attachedFiles?: Array<{ name: string; mime_type?: string; is_image?: boolean; raw_bytes?: string; url?: string }>;
  images?: Array<{ url: string; alt: string; source?: string; caption?: string }>;
  sources?: Array<{ title: string; url: string; domain: string }>;
  /** Usage ran out during this answer: Markdown handoff (courtesy margin) */
  handoff?: { name: string; url?: string; content: string };
  /** deiza work v1: trace of a Work job (plan, steps, files) */
  work?: WorkState;
  /** Inline error card (kept in the thread so the user's message never vanishes) */
  error?: boolean;
  retryOf?: string;
  retryFiles?: Array<{ name: string; mime_type?: string; is_image?: boolean; raw_bytes?: string; content?: string }>;
  /** The user pressed Stop: partial answer kept */
  stopped?: boolean;
  /** Loaded from the server (chat switch / refresh): shown at once, no entry animation */
  fromHistory?: boolean;
  /** image forge v1: an image is being generated for this answer (aspect fixed by the server) */
  imagePending?: { aspect: string; started?: number; kind?: 'image' | 'video' };
  /** work continuity v1: written while a Work job ran, read at its next step */
  steer?: boolean;
}

/** rewind v1: stored messages carry their row id; local placeholders use Date.now() */
const isServerMessageId = (id: number | string) => typeof id === 'number' && id > 0 && id < 1e11;
/** rewind v1: id of the last stored message before `idx` (0 = the thread restarts from scratch) */
const keepIdBefore = (list: Message[], idx: number): number => {
  for (let i = idx - 1; i >= 0; i--) if (isServerMessageId(list[i].id)) return list[i].id;
  return 0;
};

const DEMO_MAX_MESSAGES = 5;

// work hint v1: a deliverable plus research or photos is a job for Work
const WORK_HINT_DELIVERABLE = /\b(haz(me)?|hacer|crea(r|me)?|prepara(r|me)?|genera(r|me)?|monta(r|me)?|dise[ñn]a(r|me)?|elabora(r|me)?|make|create|build|prepare|design)\b[^.?!\n]{0,48}(pdf|presentaci|power ?point|pptx|diapositiva|dossier|informe|gu[ií]a|folleto|cat[aá]logo|report|slides|deck)/i;
const WORK_HINT_RESEARCH = /(busca|investiga|compara|fotos?|im[aá]genes|entra en|web|actualizad|[uú]ltim|precios?|research|compare|photos?|images|latest)/i;

/* ── Rotating sample prompts shown as the empty-state subtitle (fades between phrases) ── */
const SAMPLE_PROMPTS: Record<string, string[]> = {
  es: [
    'Busca noticias sobre la bolsa de valores hoy',
    'Resume en un PDF las noticias de hoy',
    'Genera una imagen de un bosque al amanecer',
    'Créame una landing page para mi negocio',
    'Explícame la teoría de la relatividad sin tecnicismos',
    'Hazme un plan de entrenamiento de 5 días',
    'Edita esta foto y cámbiame el fondo',
    'Escribe un correo formal para pedir vacaciones',
    'Dame 10 ideas de nombres para una marca de café',
    'Resuelve esta integral paso a paso',
    'Tradúceme este texto al inglés y al francés',
    'Crea una tabla comparativa de los iPhone actuales',
    'Hazme un test de 10 preguntas sobre historia',
    'Diseña el logo de una startup de tecnología',
    'Resume este PDF que te voy a subir',
    'Escríbeme un guion para un vídeo de YouTube',
    'Convierte mis apuntes en un esquema bonito',
    'Dame una receta sana con lo que tengo en la nevera',
    'Programa una calculadora en HTML y CSS',
    'Explica cómo funciona blockchain con un ejemplo',
    'Hazme un horario de estudio para los exámenes',
    'Genera un póster minimalista para un concierto',
    'Corrige y mejora la redacción de mi texto',
    'Busca los mejores destinos baratos para viajar',
    'Crea un CV profesional en PDF con mis datos',
    'Dame argumentos a favor y en contra del teletrabajo',
    'Hazme un cuento corto para dormir a un niño',
    'Analiza este código y dime cómo optimizarlo',
  ],
  en: [
    'Search for today’s stock market news',
    'Summarize today’s headlines into a PDF',
    'Generate an image of a forest at sunrise',
    'Build me a landing page for my business',
    'Explain relativity without the jargon',
    'Make me a 5-day workout plan',
    'Edit this photo and change the background',
    'Write a formal email to request time off',
    'Give me 10 brand name ideas for a coffee shop',
    'Solve this integral step by step',
    'Translate this text to Spanish and French',
    'Create a comparison table of current iPhones',
    'Make a 10-question history quiz',
    'Design a logo for a tech startup',
    'Summarize this PDF I’m about to upload',
    'Write a script for a YouTube video',
    'Turn my notes into a clean outline',
    'Give me a healthy recipe with what’s in my fridge',
    'Code a calculator in HTML and CSS',
    'Explain how blockchain works with an example',
    'Make me a study schedule for exams',
    'Generate a minimalist poster for a concert',
    'Proofread and improve my writing',
    'Find the best cheap travel destinations',
    'Create a professional CV as a PDF from my details',
    'Give me arguments for and against remote work',
    'Write a short bedtime story for a kid',
    'Review this code and tell me how to optimize it',
  ],
};

/** Greeting: depends on the hour and rotates between a few phrasings (all languages). */
function pickGreeting(t: (k: string, p?: Record<string, string | number>) => string, name: string, seed: number): string {
  const h = new Date().getHours();
  const slot = h < 6 ? 'night' : h < 13 ? 'morning' : h < 20 ? 'afternoon' : 'evening';
  const idx = 1 + (Math.floor(seed * 3) % 3);
  return t(`ws.greet.${slot}.${idx}`, { name });
}

const SamplePromptCarousel = ({ lang, onPick, work }: { lang: string; onPick?: (phrase: string) => void; work?: boolean }) => {
  const { t } = useLanguage();
  const deck = useRef<string[]>([]);
  const pos = useRef(0);
  const [phrase, setPhrase] = useState('');
  useEffect(() => {
    const pool = work
      ? [1, 2, 3, 4, 5].map(i => t(`ws.work.sample.${i}`))
      : SAMPLE_PROMPTS[lang] || [1, 2, 3, 4, 5, 6, 7, 8].map(i => t(`ws.sample.${i}`));
    const shuffle = () => {
      const a = [...pool];
      for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
      deck.current = a; pos.current = 0;
    };
    shuffle();
    setPhrase(deck.current[0]);
    const interval = setInterval(() => {
      pos.current += 1;
      if (pos.current >= deck.current.length) shuffle();
      setPhrase(deck.current[pos.current]);
    }, 5200);
    return () => clearInterval(interval);
    // `t` changes identity once the lazy dictionary lands, so the pool re-shuffles in the right language.
  }, [lang, t, work]);
  return (
    <button
      type="button"
      onClick={() => { if (phrase) { nativeHaptic('light'); onPick?.(phrase); } }}
      className="group relative max-w-full px-3 py-1.5 rounded-full font-body text-[13px] sm:text-sm text-muted-foreground/70 hover:text-foreground hover:bg-muted/40 transition-colors focus-ring overflow-hidden"
      aria-label={phrase}
    >
      <span className="text-muted-foreground/45 group-hover:text-primary/70 transition-colors">{t('ws.try')} </span>
      <span className="inline-grid align-top">
        <AnimatePresence mode="popLayout" initial={false}>
          {phrase && <motion.span
            key={phrase}
            className="italic [grid-area:1/1] whitespace-normal"
            initial={{ opacity: 0, y: 10, filter: 'blur(4px)' }}
            animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }}
            exit={{ opacity: 0, y: -10, filter: 'blur(4px)' }}
            transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
          >
            “{phrase}”
          </motion.span>}
        </AnimatePresence>
      </span>
    </button>
  );
};

const Workspace = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user, logout, isAuthenticated, loading: authLoading } = useAuth();
  // Must be initialized before any effect dependencies race it (TDZ guard)
  const isDemoMode = !isAuthenticated;
  const { t, language } = useLanguage();
  const { keyboardHeight } = useKeyboardAvoid();
  const { trigger: haptic } = useHaptics();
  const [messages, setMessages] = useState<Message[]>([]);
  const [demoCount, setDemoCount] = useState(() => Number(localStorage.getItem('deiza_demo_msg_count') || 0));
  const [currentChatId, setCurrentChatId] = useState<number | undefined>(() => {
    try {
      const p = new URLSearchParams(window.location.search).get('chat');
      if (p) { const id = parseInt(p, 10); if (!Number.isNaN(id) && id > 0) return id; }
      const saved = localStorage.getItem('deiza:activeChatId');
      if (saved) { const id = parseInt(saved, 10); if (!Number.isNaN(id) && id > 0) return id; }
    } catch {}
    return undefined;
  });
  const [artifactOpen, setArtifactOpen] = useState(false);
  const [activeArtifact, setActiveArtifact] = useState<{ name: string; type: string; content?: string } | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [model, setModelState] = useState<ModelKey>('liquid');
  // deiza work v1: Chat | Work. Work runs the agent with tools and a live browser (WorkPanel).
  const [workMode, setWorkMode] = useState(false);  // this conversation uses Work (panel, trace)
  // deiza auto v1: what the user picked under the composer
  const [modePref, setModePrefState] = useState<ChatMode>(() => {
    try { const v = localStorage.getItem('deiza:mode'); return v === 'chat' || v === 'work' ? v : 'auto'; } catch { return 'auto'; }
  });
  const [effort, setEffortState] = useState<Effort>(() => {
    try { const v = localStorage.getItem('deiza:effort'); return (v === 'low' || v === 'high' || v === 'max') ? v : 'medium'; } catch { return 'medium'; }
  });
  const gasEffort = () => {
    try { const v = localStorage.getItem('deiza:effort:gas55'); return (v === 'medium' || v === 'high' || v === 'max') ? v : 'low'; } catch { return 'low'; }
  };
  const setEffort = (e: Effort) => {
    setEffortState(e);
    try { localStorage.setItem((model === 'gas' || model === 'fast') && gas55Live() ? 'deiza:effort:gas55' : 'deiza:effort', e); } catch {}
  };
  const [workPanelOpen, setWorkPanelOpen] = useState(false);
  // browser fit v1: the computer panel can take the whole window
  const [workMax, setWorkMax] = useState(false);
  const [workShot, setWorkShot] = useState<WorkShot | null>(null);
  const workPanelDismissedRef = useRef(false);
  const setModel = (newModel: ModelKey) => {
    setModelState(newModel);
    if (currentChatId) {
      localStorage.setItem(`deiza_model_${currentChatId}`, newModel);
    }
  };
  const [userPlan, setUserPlan] = useState<string>('free');
  const [trialAvailable, setTrialAvailable] = useState(false);
  const [planUsage, setPlanUsage] = useState<{
    tokens_used: number;
    token_limit: number;
    tokens_remaining: number;
    next_reset: string;
    reset_in_seconds?: number;
    exhausted: boolean;
    weekly_used?: number;
    weekly_limit?: number;
    weekly_remaining?: number;
    weekly_pct?: number;
    weekly_exhausted?: boolean;
    weekly_reset_at?: string | null;
    weekly_reset_in_seconds?: number | null;
    /** ok | warning | grace (courtesy margin while finishing work) | exhausted */
    state?: string;
  } | null>(null);
  // Monotonic deadline for the usage countdown — immune to wrong device clocks
  const resetDeadlineRef = useRef(0);
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 1024);
  // Mobile sidebar — motion value drives real-time position + backdrop opacity
  const mobileSidebarX = useMotionValue(-MOBILE_SIDEBAR_W);
  const mobileSidebarOpacity = useTransform(mobileSidebarX, [-MOBILE_SIDEBAR_W, 0], [0, 1]);
  const mobileSidebarPointerEvents = useTransform(mobileSidebarX, (v: number) => v <= -MOBILE_SIDEBAR_W + 2 ? 'none' : 'auto');
  const sidebarOpenRef = useRef(false); // stale-closure-safe ref
  const [chats, setChats] = useState<Chat[]>([]);
  // ── Projects ──
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectPanelId, setProjectPanelId] = useState<number | null>(null);
  const [activeProjectId, setActiveProjectId] = useState<number | null>(null);
  const [creatingProject, setCreatingProject] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  // Track which chats the user has SEEN (chatId -> messageCount at last view)
  // so we can show a small "new" dot when an answer arrives in a chat the user isn't on.
  const [seenChats, setSeenChats] = useState<Record<number, number>>(() => {
    try { return JSON.parse(localStorage.getItem('deiza:chatSeen') || '{}'); } catch { return {}; }
  });
  const markChatSeen = useCallback((chatId: number, count: number) => {
    setSeenChats(prev => {
      if (prev[chatId] === count) return prev;
      const next = { ...prev, [chatId]: count };
      try { localStorage.setItem('deiza:chatSeen', JSON.stringify(next)); } catch { /* noop */ }
      return next;
    });
  }, []);
  // Ref so async callbacks see the latest currentChatId without closure staleness
  const currentChatIdRef = useRef<number | null>(currentChatId ?? null);
  // Chats currently being processed by the AI — shown as spinner in the sidebar
  const [processingChatIds, setProcessingChatIds] = useState<Set<number>>(new Set());
  const markProcessing = useCallback((chatId: number, on: boolean) => {
    setProcessingChatIds(prev => {
      const next = new Set(prev);
      if (on) next.add(chatId); else next.delete(chatId);
      return next;
    });
  }, []);
  // ── Background generations ──
  // Tasks keep running server-side even if this device closed the chat / laptop
  // slept: the sidebar + message area resume watching live, and stop cancels it.
  const remoteGensRef = useRef<Record<string, { status: string; content: string; thinking: string; ts: number }>>({});
  const [remoteGenDetail, setRemoteGenDetail] = useState<Awaited<ReturnType<typeof api.getGeneration>>>(null);
  const remoteGenDetailRef = useRef<Awaited<ReturnType<typeof api.getGeneration>>>(null);
  // image forge v1: the chat whose answer this device is streaming right now, and whether the
  // next reload must reveal (not just show) an image that finished in the background.
  const streamChatIdRef = useRef<number | null>(null);
  const revealImageRef = useRef(false);
  // local browser v1: a Work answer that drives this computer's browser stays attached when you
  // switch chats (its requests come through this stream); back on it, the thread reloads at the end.
  const streamLocalRef = useRef(false);
  const streamVisibleRef = useRef(true);
  const [editingChatId, setEditingChatId] = useState<number | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  // Mobile long-press action sheet for a chat (rename / delete)
  const [sheetChat, setSheetChat] = useState<Chat | null>(null);
  // In-app delete confirmation (replaces window.confirm)
  const [confirmDeleteChatId, setConfirmDeleteChatId] = useState<number | null>(null);
  const chatLpTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const chatLpStart = useRef<{ x: number; y: number } | null>(null);
  /** Per-row long-press handlers (mobile sidebar). One timer is enough — only one touch at a time. */
  const chatLongPressHandlers = (chat: Chat) => ({
    // right click (desktop and the Windows/macOS app) opens the same actions as a long press
    onContextMenu: (e: React.MouseEvent) => { e.preventDefault(); haptic('light'); setSheetChat(chat); },
    onTouchStart: (e: React.TouchEvent) => {
      const t = e.touches[0];
      chatLpStart.current = { x: t.clientX, y: t.clientY };
      chatLpTimer.current = setTimeout(() => {
        chatLpTimer.current = null;
        try { navigator.vibrate?.(10); } catch { /* noop */ }
        haptic('medium');
        setSheetChat(chat);
      }, 420);
    },
    onTouchMove: (e: React.TouchEvent) => {
      if (!chatLpStart.current || !chatLpTimer.current) return;
      const t = e.touches[0];
      if (Math.abs(t.clientX - chatLpStart.current.x) > 10 || Math.abs(t.clientY - chatLpStart.current.y) > 10) {
        clearTimeout(chatLpTimer.current);
        chatLpTimer.current = null;
      }
    },
    onTouchEnd: () => {
      if (chatLpTimer.current) { clearTimeout(chatLpTimer.current); chatLpTimer.current = null; }
    },
  });
  const [showNameDialog, setShowNameDialog] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const messagesContainerRef = useRef<HTMLDivElement>(null);
  const streamingMsgIdRef = useRef<number | null>(null);
  const handleNewChatRef = useRef<(() => void) | null>(null);
  const handleStopRef = useRef<(() => void) | null>(null);
  // Guards for the background-generation poller (see effect below)
  const lastLocalDoneRef = useRef(0);
  const showedRemoteRef = useRef(false);
  const [streamingThinkingSteps, setStreamingThinkingSteps] = useState<string[]>([]);
  const abortControllerRef = useRef<AbortController | null>(null);
  const cancelStreamRef = useRef<(() => void) | null>(null);
  const lastUserMessageRef = useRef<string>('');
  const [restoredInput, setRestoredInput] = useState<string>('');
  // Dark mode only — the app is dark by design, no light theme
  const [isMobile, setIsMobile] = useState(() => window.innerWidth < 1024);
  // Sticky-bottom scrolling: follow the stream only while the reader is at the
  // bottom; never yank the view after a response finishes.
  const userScrolledUpRef = useRef(false);
  const isNearBottomRef = useRef(true);
  const scrollIntentRef = useRef<'send' | 'load' | null>(null);
  const [showScrollDown, setShowScrollDown] = useState(false);
  const isStreamingRef = useRef(false);
  const streamingRawContentRef = useRef('');
  const autoArtifactOpenedRef = useRef(false);
  // Throttle streaming renders — only update DOM at most every 50ms
  const streamingThrottleRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingStreamUpdateRef = useRef<{ content: string; id: number } | null>(null);
  // Stores artifact detected during streaming so onDone can fall back to it
  const streamingArtifactRef = useRef<{ name: string; type: string; content?: string } | null>(null);
  // Artifact history for back/forward navigation
  const [artifactHistory, setArtifactHistory] = useState<Array<{ name: string; type: string; content?: string }>>([]);
  const [artifactHistoryIndex, setArtifactHistoryIndex] = useState(-1);

  // Force dark mode (the only theme)
  useEffect(() => {
    document.documentElement.classList.add('dark');
    localStorage.setItem('deiza-dark-mode', 'true');
  }, []);

  // Deiza for desktop: inside the app the Code button switches the app to Code mode and the
  // download button is hidden (also in the iOS app).
  const inDesktopApp = isDesktopApp();
  const showDesktopDownload = !inDesktopApp && !isNative();
  const openCode = useCallback(() => {
    // Everyone can open Code to see how it works; running it needs Friend or Signet (enforced by the API).
    const bridge = desktopBridge();
    if (bridge) bridge.openCode();
    else navigate('/code');
  }, [userPlan, navigate, t]);

  // GAS gets one announcement now and a separate note at release. Other notes wait for another visit.
  const gasLive55 = useGas55Live();
  useEffect(() => {
    if ((model === 'gas' || model === 'fast') && gasLive55) setEffortState(gasEffort());
    else {
      try { const v = localStorage.getItem('deiza:effort'); setEffortState((v === 'low' || v === 'high' || v === 'max') ? v : 'medium'); } catch { setEffortState('medium'); }
    }
  }, [model, gasLive55]);
  const [gas55Open, setGas55Open] = useState(false);
  const gas55ShownRef = useRef(false);
  useEffect(() => {
    if (!isAuthenticated || !user?.id || gas55Seen(user.id, gasLive55)) return;
    gas55ShownRef.current = true;
    setLiquid55Open(false);
    setAnnounceOpen(false);
    const id = setTimeout(() => setGas55Open(true), 900);
    return () => clearTimeout(id);
  }, [isAuthenticated, user?.id, gasLive55]);
  const closeGas55 = useCallback(() => {
    markGas55Seen(user?.id, gasLive55);
    setGas55Open(false);
  }, [user?.id, gasLive55]);

  // Liquid gets priority over the desktop note when no GAS announcement is due.
  const live55 = useLiquid55Live();
  const [liquid55Open, setLiquid55Open] = useState(false);
  const liquid55ShownRef = useRef(false);
  useEffect(() => {
    if (!isAuthenticated || !user?.id) return;
    if (gas55ShownRef.current || !gas55Seen(user.id, gasLive55)) return;
    if (liquid55Seen(user.id)) return;
    liquid55ShownRef.current = true;
    const id = setTimeout(() => setLiquid55Open(true), 900);
    return () => clearTimeout(id);
  }, [isAuthenticated, user?.id, live55, gasLive55]);
  const closeLiquid55 = useCallback(() => { markLiquid55Seen(user?.id); setLiquid55Open(false); }, [user?.id]);

  // One-time launch note for Solid 5.5 (paid plans). It goes before the desktop note and after GAS.
  const solid55Now = useSolid55Live();
  const [solid55Open, setSolid55Open] = useState(false);
  const solid55ShownRef = useRef(false);
  useEffect(() => {
    if (!isAuthenticated || !user?.id || !solid55Now) return;
    if (gas55ShownRef.current || !gas55Seen(user.id, gasLive55)) return;
    if (solid55Seen(user.id) || liquid55ShownRef.current) return;
    solid55ShownRef.current = true;
    const id = setTimeout(() => setSolid55Open(true), 900);
    return () => clearTimeout(id);
  }, [isAuthenticated, user?.id, solid55Now, gasLive55]);
  const closeSolid55 = useCallback(() => { markSolid55Seen(user?.id); setSolid55Open(false); }, [user?.id]);

  // One-time launch note (Deiza for desktop) for accounts opening the workspace after the release
  const [announceOpen, setAnnounceOpen] = useState(false);
  useEffect(() => {
    if (!isAuthenticated || !user?.id) return;
    if (gas55ShownRef.current || !gas55Seen(user.id, gasLive55)) return;
    if (liquid55ShownRef.current || !liquid55Seen(user.id)) return;
    if (solid55ShownRef.current || !solid55Seen(user.id)) return;
    if (announcementSeen(user.id)) return;
    const id = setTimeout(() => setAnnounceOpen(true), 900);
    return () => clearTimeout(id);
  }, [isAuthenticated, user?.id, live55, gasLive55, solid55Now]);
  const closeAnnouncement = useCallback(() => { markAnnouncementSeen(user?.id); setAnnounceOpen(false); }, [user?.id]);

  // Floating announcement toast for Deiza Code
  const [codeBannerOpen, setCodeBannerOpen] = useState(false);
  useEffect(() => {
    try {
      if (localStorage.getItem('deiza:announce:capu-2026-10') === '1') return;
      const timer = setTimeout(() => setCodeBannerOpen(true), 1500);
      return () => clearTimeout(timer);
    } catch {}
  }, []);
  const closeCodeBanner = useCallback(() => {
    try { localStorage.setItem('deiza:announce:capu-2026-10', '1'); } catch {}
    setCodeBannerOpen(false);
  }, []);

  // Deep link ?model=liquid (from the news page CTA)
  useEffect(() => {
    const m = searchParams.get('model');
    if (m && ['gas', 'liquid', 'solid', 'liquid45'].includes(m)) {
      setModelState(m as ModelKey);
      const next = new URLSearchParams(searchParams);
      next.delete('model');
      setSearchParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Mobile detection
  useEffect(() => {
    const onResize = () => setIsMobile(window.innerWidth < 1024);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // Keyboard shortcuts: Ctrl/Cmd+K = new chat, Ctrl/Cmd+B = toggle sidebar
  useEffect(() => {
    if (!isAuthenticated) return;
    const onKey = (e: KeyboardEvent) => {
      // Esc stops the current generation (desktop power-user path)
      if (e.key === 'Escape' && isStreamingRef.current) {
        e.preventDefault();
        handleStopRef.current?.();
        return;
      }
      const mod = e.ctrlKey || e.metaKey;
      if (!mod) return;
      if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        handleNewChatRef.current?.();
      } else if (e.key === 'b' || e.key === 'B') {
        e.preventDefault();
        setSidebarOpen(v => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isAuthenticated]);

  // Sync sidebarOpenRef so touch handlers don't capture stale closure
  useEffect(() => { sidebarOpenRef.current = sidebarOpen; }, [sidebarOpen]);

  // Animate mobileSidebarX when sidebarOpen state changes (spring snap)
  useEffect(() => {
    if (!isMobile) return;
    motionAnimate(mobileSidebarX, sidebarOpen ? 0 : -MOBILE_SIDEBAR_W, {
      type: 'spring', stiffness: 360, damping: 36, mass: 0.75,
    });
  }, [sidebarOpen, isMobile]);

  // Mobile real-time drag gesture — finger follows sidebar
  useEffect(() => {
    if (!isMobile) return;
    let startX = 0, startY = 0, dragging = false, fromEdge = false;

    const onTouchStart = (e: TouchEvent) => {
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
      dragging = false;
      fromEdge = startX < 48;
    };

    const onTouchMove = (e: TouchEvent) => {
      const dx = e.touches[0].clientX - startX;
      const dy = Math.abs(e.touches[0].clientY - startY);
      if (!dragging) {
        if (Math.abs(dx) < 6) return;
        if (dy > Math.abs(dx) * 1.3) return; // mostly vertical — ignore
        dragging = true;
      }
      const isOpen = sidebarOpenRef.current;
      if (isOpen && dx < 0) {
        mobileSidebarX.set(Math.max(-MOBILE_SIDEBAR_W, Math.min(0, dx)));
      } else if (!isOpen && dx > 0 && fromEdge) {
        mobileSidebarX.set(Math.max(-MOBILE_SIDEBAR_W, Math.min(0, -MOBILE_SIDEBAR_W + dx)));
      }
    };

    const onTouchEnd = (e: TouchEvent) => {
      const dx = e.changedTouches[0].clientX - startX;
      const isOpen = sidebarOpenRef.current;
      const snap = () => motionAnimate(mobileSidebarX, isOpen ? 0 : -MOBILE_SIDEBAR_W, {
        type: 'spring', stiffness: 420, damping: 40, mass: 0.75,
      });
      if (!dragging) { snap(); return; }
      const threshold = MOBILE_SIDEBAR_W * 0.3;
      if (isOpen && dx < -threshold) setSidebarOpen(false);
      else if (!isOpen && dx > threshold && fromEdge) setSidebarOpen(true);
      else snap();
    };

    document.addEventListener('touchstart', onTouchStart, { passive: true });
    document.addEventListener('touchmove', onTouchMove, { passive: true });
    document.addEventListener('touchend', onTouchEnd, { passive: true });
    return () => {
      document.removeEventListener('touchstart', onTouchStart);
      document.removeEventListener('touchmove', onTouchMove);
      document.removeEventListener('touchend', onTouchEnd);
    };
  }, [isMobile]);


  const scrollToBottom = useCallback((behavior: ScrollBehavior = 'smooth') => {
    const el = messagesContainerRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
    isNearBottomRef.current = true;
    userScrolledUpRef.current = false;
    setShowScrollDown(false);
  }, []);

  // Track where the reader is (always, not only while streaming)
  const handleMessagesScroll = useCallback((e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const near = distFromBottom < 96;
    isNearBottomRef.current = near;
    userScrolledUpRef.current = !near;
    const show = distFromBottom > 260;
    setShowScrollDown(prev => (prev === show ? prev : show));
  }, []);


  // Push body up when iOS keyboard appears so chat input stays visible
  useEffect(() => {
    document.documentElement.style.setProperty('--keyboard-height', keyboardHeight > 0 ? keyboardHeight + 'px' : '0px');
  }, [keyboardHeight]);

  // Scroll policy: jump on chat load, glide on send, follow the stream while at
  // the bottom — and leave the reader alone otherwise.
  // A loaded chat is placed at the bottom BEFORE the first paint (no frame at the previous
  // chat's scroll position), and stays pinned there while its images and cards finish
  // loading, unless the reader scrolls away.
  const pinUntilRef = useRef(0);
  useLayoutEffect(() => {
    if (scrollIntentRef.current !== 'load') return;
    scrollIntentRef.current = null;
    const el = messagesContainerRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    isNearBottomRef.current = true;
    userScrolledUpRef.current = false;
    setShowScrollDown(false);
    pinUntilRef.current = Date.now() + 2500;
  }, [messages]);

  useEffect(() => {
    const el = messagesContainerRef.current;
    const content = el?.firstElementChild;
    if (!el || !content || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (Date.now() < pinUntilRef.current && !userScrolledUpRef.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [currentChatId, artifactOpen]);

  useEffect(() => {
    const intent = scrollIntentRef.current;
    if (intent === 'send') {
      scrollIntentRef.current = null;
      requestAnimationFrame(() => scrollToBottom('smooth'));
      return;
    }
    if (isStreamingRef.current && isNearBottomRef.current) scrollToBottom('auto');
  }, [messages, scrollToBottom]);

  // Streaming thinking steps / remote generation also grow the thread
  useEffect(() => {
    if (isNearBottomRef.current && (isStreamingRef.current || remoteGenDetail)) scrollToBottom('auto');
  }, [streamingThinkingSteps, remoteGenDetail, scrollToBottom]);

  // Load plan & usage for authenticated users
  const loadPlanData = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const res = await fetch(`${API_URL}/api/plan`, { credentials: 'include', headers: authHeaders() });
      if (res.ok) {
        const data = await res.json();
        setUserPlan(data.plan || 'free');
        setTrialAvailable(!!data.trial_available);
        const usage = data.usage;
        if (usage && typeof usage.reset_in_seconds === 'number' && usage.reset_in_seconds > 0 && usage.tokens_used > 0) {
          resetDeadlineRef.current = performance.now() + usage.reset_in_seconds * 1000;
        } else {
          resetDeadlineRef.current = 0;
        }
        setPlanUsage(usage || null);
      }
    } catch { /* silent */ }
  }, [isAuthenticated]);

  useEffect(() => { loadPlanData(); }, [loadPlanData]);
  useEffect(() => {
    const on = () => loadPlanData();
    window.addEventListener('deiza:plan-changed', on);
    return () => window.removeEventListener('deiza:plan-changed', on);
  }, [loadPlanData]);

  // Live usage countdown + periodic refresh so %/time never look stuck.
  const [usageTick, setUsageTick] = useState(Date.now());
  useEffect(() => {
    const id = setInterval(() => {
      setUsageTick(Date.now());
      if (document.visibilityState === 'visible') loadPlanData();
    }, 60000);
    const onFocus = () => { if (document.visibilityState === 'visible') loadPlanData(); };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onFocus);
    return () => {
      clearInterval(id);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onFocus);
    };
  }, [loadPlanData]);

  useEffect(() => {
    if (isAuthenticated) void syncMemoryFromServer();
  }, [isAuthenticated]);

  // Load chat history for authenticated users
  const loadChats = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const response = await api.getChatHistory();
      setChats(Array.isArray(response?.chats) ? response.chats : []);
    } catch { /* silent */ }
  }, [isAuthenticated]);

  useEffect(() => { loadChats(); }, [loadChats]);

  // Reload the messages of the currently-open chat from the server (null if it could not)
  const refreshCurrentMessages = useCallback(async (): Promise<Message[] | null> => {
    const cid = currentChatIdRef.current;
    if (!cid) return null;
    try {
      const response = await api.getChatMessages(cid);
      const mapped = response.messages.map((msg: any) => {
        const persisted = (msg.artifact && typeof msg.artifact === 'object' && msg.artifact.name) ? msg.artifact : null;
        const extracted = persisted ? null : _extractArtifactFromContent(msg.content || '');
        return {
          id: msg.id, role: msg.role, content: msg.content,
          artifact: persisted || extracted || undefined,
          attachedFiles: Array.isArray(msg.attachments) && msg.attachments.length > 0 ? msg.attachments : undefined,
          sources: msg.meta?.sources?.length ? msg.meta.sources : undefined,
          images: msg.meta?.images?.length ? msg.meta.images : undefined,
          handoff: msg.meta?.handoff?.content ? msg.meta.handoff : undefined,
          work: workFromMeta(msg.meta?.work),
          fromHistory: true,
        };
      });
      if (revealImageRef.current) {
        revealImageRef.current = false;
        const last = mapped[mapped.length - 1];
        if (last && last.role === 'assistant' && last.artifact?.type === 'image') last.fromHistory = false;
      }
      if (currentChatIdRef.current !== cid) return null;
      scrollIntentRef.current = 'load';
      setMessages(mapped);
      setCurrentChatId(cid);
      setWorkMode((response as any).chat?.mode === 'work');
      return mapped;
    } catch (e: any) {
      const errMsg = String(e?.message || '');
      if (errMsg.includes('not found') || errMsg.includes('404')) {
        try { localStorage.removeItem('deiza:activeChatId'); } catch {}
        currentChatIdRef.current = null;
        setCurrentChatId(undefined);
      }
      return null;
    }
  }, []);

  // live watch v2
  // A live answer may only leave the screen when the server itself says it stopped. A failed
  // request is "don't know", never "finished": treating it as finished reloaded the thread
  // before the answer was saved and the running Work job vanished until a manual refresh.
  const peekGeneration = useCallback(async (cid: number): Promise<{ ok: boolean; detail: any }> => {
    try {
      const res = await fetch(`${API_URL}/api/chats/${cid}/gen`, { credentials: 'include', headers: authHeaders() });
      if (!res.ok) return { ok: res.status === 404, detail: null };
      const d = await res.json();
      return { ok: true, detail: d && d.status !== 'none' && !d.error ? d : null };
    } catch {
      return { ok: false, detail: null };
    }
  }, []);

  // The server finished: load the saved answer FIRST, then drop the live view, so there is no
  // blank gap. If the answer is not in the thread yet (save still landing), keep watching.
  const settleTriesRef = useRef(0);
  const settleRemote = useCallback(async (cid: number) => {
    if (remoteGenDetailRef.current?.image) revealImageRef.current = true;
    const mapped = await refreshCurrentMessages();
    if (currentChatIdRef.current !== cid) return;
    const saved = !!mapped && mapped.length > 0 && mapped[mapped.length - 1].role === 'assistant';
    if (!saved && remoteGenDetailRef.current && ++settleTriesRef.current < 5) return;
    settleTriesRef.current = 0;
    revealImageRef.current = false;
    remoteGenDetailRef.current = null;
    setRemoteGenDetail(null);
    showedRemoteRef.current = false;
    markProcessing(cid, false);
    void loadChats();
  }, [refreshCurrentMessages, loadChats, markProcessing]);

  // stream-recovery v1
  // The SSE connection dropped (proxy, sleep, flaky network) but the server keeps generating
  // and persists the answer: hand the chat to the background poller (live progress) or, if it
  // already finished, reload the thread. The user never has to refresh to see the result.
  const recoverFromServer = useCallback(async (cid: number, placeholderId?: number) => {
    let peek = await peekGeneration(cid);
    for (let i = 0; !peek.ok && i < 3; i++) {
      await new Promise(r => setTimeout(r, 1500 * (i + 1)));
      if (currentChatIdRef.current !== cid) return;
      peek = await peekGeneration(cid);
    }
    if (currentChatIdRef.current !== cid) return;
    // The live view under the thread takes over from the local placeholder (else the trail shows twice).
    const dropPlaceholder = () => {
      if (placeholderId != null) setMessages(prev => prev.filter(m => !(m.id === placeholderId && !m.content && !m.artifact)));
    };
    if (peek.detail && peek.detail.status === 'generating') {
      dropPlaceholder();
      remoteGenDetailRef.current = peek.detail;
      setRemoteGenDetail(peek.detail);
      showedRemoteRef.current = true;
      markProcessing(cid, true);
      return;
    }
    if (!peek.ok) {
      // Still offline: keep a loader up and let the poller find out what happened.
      dropPlaceholder();
      const pending = { status: 'generating', content: '', thinking: '', ts: 0 } as any;
      remoteGenDetailRef.current = pending;
      setRemoteGenDetail(pending);
      showedRemoteRef.current = true;
      return;
    }
    remoteGenDetailRef.current = remoteGenDetailRef.current || ({ status: 'done', content: '', thinking: '', ts: 0 } as any);
    await settleRemote(cid);
  }, [peekGeneration, settleRemote, markProcessing]);

  // Poll server-side background generations: if a chat is generating on the
  // server (chat closed on this device, laptop asleep, or another device), show
  // the live "cargando" + partial content here and let STOP cancel it.
  useEffect(() => {
    if (!isAuthenticated || isDemoMode) return;
    let alive = true;
    const tick = async () => {
      try {
        const gens = await api.getGenerations();
        if (!alive) return;
        remoteGensRef.current = gens;
        let cid = currentChatIdRef.current;
        // If no chat is currently selected, but there is an active generation for this user,
        // auto-attach to that chat!
        if (!cid && Object.keys(gens).length > 0 && showedRemoteRef.current) {
          const genCids = Object.keys(gens).map(k => parseInt(k, 10)).filter(k => !Number.isNaN(k));
          if (genCids.length > 0) {
            cid = genCids[0];
            currentChatIdRef.current = cid;
            setCurrentChatId(cid);
            setSearchParams({ chat: String(cid) }, { replace: true });
            try { localStorage.setItem('deiza:activeChatId', String(cid)); } catch {}
            void refreshCurrentMessages();
          }
        }
        const gen = cid ? gens[String(cid)] : undefined;
        // live watch v2: the list only says where to look. Whether the chat on screen is still
        // running is asked to that chat directly, and only a real answer may end the live view.
        const watching = !!remoteGenDetailRef.current;
        if (cid && (gen || watching) && (!isStreamingRef.current || streamChatIdRef.current !== cid)) {
          const { ok, detail } = await peekGeneration(cid);
          if (!alive || currentChatIdRef.current !== cid || !ok) return;
          if (detail && detail.status === 'generating') {
            // Never take over a generation this device just completed (persist race)
            if (Date.now() - lastLocalDoneRef.current > 8000) {
              remoteGenDetailRef.current = detail;
              setRemoteGenDetail(detail);
              showedRemoteRef.current = true;
              markProcessing(cid, true);
            }
          } else if (watching || showedRemoteRef.current) {
            // Finished / cancelled: the final message is (or is about to be) in the DB.
            await settleRemote(cid);
          }
        }
      } catch { /* silent */ }
    };
    // Poll every 1.5 s while something is generating, otherwise every 8 s
    let timer: ReturnType<typeof setTimeout> | null = null;
    let busyHint = false;
    const loop = async () => {
      if (!alive) return;
      if (document.visibilityState === 'visible') {
        await tick();
        busyHint = isStreamingRef.current || !!remoteGenDetailRef.current || (Object.keys(remoteGensRef.current).length > 0);
      }
      if (!alive) return;
      timer = setTimeout(loop, busyHint ? 1500 : 8000);
    };
    const onVisible = () => { if (document.visibilityState === 'visible') { if (timer) clearTimeout(timer); void loop(); } };
    document.addEventListener('visibilitychange', onVisible);
    void loop();
    return () => { alive = false; if (timer) clearTimeout(timer); document.removeEventListener('visibilitychange', onVisible); };
  }, [isAuthenticated, isDemoMode, refreshCurrentMessages, loadChats, peekGeneration, settleRemote, markProcessing]);

  // Immediate check for background generation on mount/refresh
  useEffect(() => {
    if (!isAuthenticated || isDemoMode) return;
    const cid = currentChatIdRef.current || (typeof window !== 'undefined' ? parseInt(new URLSearchParams(window.location.search).get('chat') || localStorage.getItem('deiza:activeChatId') || '', 10) : undefined);
    if (cid && !Number.isNaN(cid) && cid > 0) {
      api.getGeneration(cid).then(detail => {
        if (detail && detail.status === 'generating') {
          remoteGenDetailRef.current = detail;
          setRemoteGenDetail(detail);
          showedRemoteRef.current = true;
          markProcessing(cid, true);
        }
      }).catch(() => {});
    }
  }, [isAuthenticated, isDemoMode]);

  // After chats load on mount, auto-select the chat from URL (?chat=ID) so F5 preserves state
  const [initialChatLoaded, setInitialChatLoaded] = useState(false);
  // While a ?chat= restore is in flight, keep the empty-state hero hidden so the
  // greeting doesn't flash (and then have to animate away) before messages land.
  const [restoringChat, setRestoringChat] = useState<boolean>(() => {
    try {
      return !!(new URLSearchParams(window.location.search).get('chat') || localStorage.getItem('deiza:activeChatId'));
    } catch { return false; }
  });
  useEffect(() => {
    if (!restoringChat) return;
    if (!authLoading && !isAuthenticated) { setRestoringChat(false); return; }
    const guard = setTimeout(() => setRestoringChat(false), 6000);
    return () => clearTimeout(guard);
  }, [restoringChat, authLoading, isAuthenticated]);
  useEffect(() => {
    if (initialChatLoaded || chats.length === 0) return;
    const urlChatId = searchParams.get('chat') || localStorage.getItem('deiza:activeChatId');
    let restoring = false;
    if (urlChatId) {
      const id = parseInt(urlChatId, 10);
      if (!Number.isNaN(id) && chats.some(c => c.id === id) && (currentChatId !== id || messages.length === 0)) {
        restoring = true;
        Promise.resolve(handleChatSelect(id)).finally(() => setRestoringChat(false));
      }
    }
    if (!restoring) setRestoringChat(false);
    setInitialChatLoaded(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chats]);

  // First time we see a chat, mark its current count as "seen" so older chats don't all glow red
  useEffect(() => {
    let needsUpdate = false;
    const next = { ...seenChats };
    chats.forEach(c => {
      if (!(c.id in next)) { next[c.id] = c.message_count; needsUpdate = true; }
    });
    if (needsUpdate) {
      setSeenChats(next);
      try { localStorage.setItem('deiza:chatSeen', JSON.stringify(next)); } catch { /* noop */ }
    }
  }, [chats, seenChats]);

  // Helper used by sidebar rendering
  const isChatUnread = (chat: Chat) =>
    currentChatId !== chat.id && chat.message_count > (seenChats[chat.id] ?? 0);

  // Keep ref in sync with state (so async onDone callbacks see the latest chat the user is on)
  useEffect(() => {
    currentChatIdRef.current = currentChatId ?? null;
    if (currentChatId) {
      try { localStorage.setItem('deiza:activeChatId', String(currentChatId)); } catch {}
    }
  }, [currentChatId]);

  // Show name setup dialog for new users whose name was auto-generated from email
  useEffect(() => {
    if (!user) return;
    const emailPrefix = user.email.split('@')[0];
    const isAutoName =
      user.name === emailPrefix ||
      user.name === emailPrefix.charAt(0).toUpperCase() + emailPrefix.slice(1);
    const key = `deiza_name_set_${user.id}`;
    if (isAutoName && !localStorage.getItem(key)) {
      // Small delay so workspace finishes rendering first
      const timer = setTimeout(() => setShowNameDialog(true), 800);
      return () => clearTimeout(timer);
    }
  }, [user]);

  // Auto-name chat with AI-generated title
  const autoNameChat = useCallback(async (chatId: number, firstUserMessage: string) => {
    try {
      // Call backend to generate title
      const titleRes = await fetch(`${import.meta.env.VITE_API_URL ?? ''}/api/chat/${chatId}/title`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({ language, message: firstUserMessage }),
      });
      if (titleRes.ok) {
        const { title } = await titleRes.json();
        setChats(prev => prev.map(c => c.id === chatId ? { ...c, title } : c));
      }
    } catch { /* silent */ }
  }, [language]);

  /** Extract a code block from raw streaming content (skips artifact blocks) */
  const extractStreamingCode = (raw: string): { lang: string; code: string; textBefore: string; textAfter: string } | null => {
    if (raw.includes('```artifact')) return null;
    const idx = raw.indexOf('```');
    if (idx < 0) return null;
    const afterTicks = raw.substring(idx + 3);
    const nlIdx = afterTicks.indexOf('\n');
    if (nlIdx < 0) return null;
    const lang = afterTicks.substring(0, nlIdx).trim();
    if (!lang || !/^[a-zA-Z]+$/.test(lang)) return null;
    const lower = lang.toLowerCase();
    if (['question', 'mermaid', 'chart', 'thought', 'options', 'text', 'markdown', 'md'].includes(lower)) return null;
    const codeStart = afterTicks.substring(nlIdx + 1);
    const closeIdx = codeStart.indexOf('```');
    const code = closeIdx >= 0 ? codeStart.substring(0, closeIdx) : codeStart;
    if (code.length < 60) return null;
    const textBefore = raw.substring(0, idx).trim();
    const textAfter = closeIdx >= 0 ? codeStart.substring(closeIdx + 3).trim() : '';
    return { lang, code, textBefore, textAfter };
  };

  /** Process a streaming chunk: detect code blocks → auto-open artifact panel.
   *  Throttled to max 1 DOM update per 50ms to prevent OOM from rapid re-renders. */
  const handleStreamChunk = useCallback((chunk: string, id: number) => {
    if (streamingRawContentRef.current === '' && chunk) nativeHaptic('selection');
    streamingRawContentRef.current += chunk;
    const raw = streamingRawContentRef.current;

    // Store the latest pending update
    pendingStreamUpdateRef.current = { content: raw, id };

    // If a throttle timer is already scheduled, let it pick up the latest value
    if (streamingThrottleRef.current) return;

    streamingThrottleRef.current = setTimeout(() => {
      streamingThrottleRef.current = null;
      const pending = pendingStreamUpdateRef.current;
      if (!pending) return;
      pendingStreamUpdateRef.current = null;

      const { content: latestRaw, id: latestId } = pending;
      const extracted = extractStreamingCode(latestRaw);
      if (extracted) {
        const { lang, code, textBefore } = extracted;
        const extMap: Record<string, string> = {
          python: 'py', javascript: 'js', typescript: 'ts', tsx: 'tsx', jsx: 'jsx',
          html: 'html', css: 'css', json: 'json', sql: 'sql', bash: 'sh',
          rust: 'rs', go: 'go', java: 'java', cpp: 'cpp', ruby: 'rb', php: 'php',
          csharp: 'cs', swift: 'swift', kotlin: 'kt',
        };
        const ext = extMap[lang] || lang;
        // Track artifact for onDone fallback — do NOT open panel yet (code is still partial)
        streamingArtifactRef.current = { name: `code.${ext}`, type: lang, content: code };
        // Show text before the code block while streaming
        setMessages(prev => prev.map(m =>
          m.id === latestId ? { ...m, content: textBefore || latestRaw } : m
        ));
      } else {
        // Hide any in-progress code block — truncate at first ``` so partial HTML never shows
const artifactMarker = latestRaw.indexOf('```artifact');
        if (artifactMarker >= 0) {
          // Artifact streaming in: the shared finder locates the real closing fence (the content
          // carries its own ```chart / ```mermaid / code fences) and parses the JSON tolerantly.
          const block = findArtifactBlock(latestRaw, artifactMarker);
          const parsedArt = block ? parseArtifactSpec(block.spec).art : null;
          const artName = parsedArt?.name || 'documento.pdf';
          const artType = parsedArt?.type || (artName.split('.').pop() || 'pdf');
          const artContent = parsedArt?.content || '';

          streamingArtifactRef.current = { name: artName, type: artType, content: artContent };
          const textBefore = latestRaw.substring(0, artifactMarker).trim();
          setMessages(prev => prev.map(m =>
            m.id === latestId ? { ...m, content: textBefore, artifact: streamingArtifactRef.current || undefined } : m
          ));
        } else {
          const codeStart = latestRaw.indexOf('```');
          const displayRaw = codeStart >= 0 ? latestRaw.substring(0, codeStart).trim() : latestRaw;
          setMessages(prev => prev.map(m =>
            m.id === latestId ? { ...m, content: displayRaw } : m
          ));
        }
      }
    }, model === 'gas' || model === 'fast' ? 80 : 50);
  }, [model]);

  const demoMessageCount = isDemoMode ? messages.filter(m => m.role === 'user').length : 0;

  /** Answer picked from an inline question card: goes out as a normal user message */
  const messageQueue = useMessageQueue(user?.id);
  const dispatchingQueueRef = useRef(false);
  const queueWaitUntilRef = useRef(0);
  const handleSendRef = useRef<((content: string, files?: any[], options?: WorkSendOptions) => boolean | void) | null>(null);
  const handleChatSelectRef = useRef<(chatId: number) => Promise<void>>();
  const [pendingBrowserSend, setPendingBrowserSend] = useState<{ chatId: number; text: string; options: WorkSendOptions } | null>(null);
  const handleQuickReply = useCallback((text: string) => {
    haptic('light');
    handleSendRef.current?.(text);
  }, [haptic]);
  // rewind v1: edit a sent message / regenerate the last answer (stable callbacks keep ChatMessage memoized)
  const rewindMessagesRef = useRef<Message[]>([]);
  rewindMessagesRef.current = messages;
  const handleEditMessage = useCallback((messageId: string | number, text: string) => {
    const list = rewindMessagesRef.current;
    const idx = list.findIndex(m => m.id === messageId);
    if (idx < 0 || !text.trim()) return;
    const files = (list[idx].attachedFiles || []).filter(f => f.raw_bytes);
    handleSendRef.current?.(text, files, { rewind: { edit_after: keepIdBefore(list, idx) }, truncateAt: idx });
  }, []);
  const handleRegenerate = useCallback((messageId: string | number) => {
    const list = rewindMessagesRef.current;
    const idx = list.findIndex(m => m.id === messageId);
    const prevUser = [...list.slice(0, Math.max(0, idx))].reverse().find(m => m.role === 'user');
    if (idx < 0 || !prevUser || typeof messageId !== 'number' || !isServerMessageId(messageId)) return;
    handleSendRef.current?.(prevUser.content, [], { rewind: { regenerate_of: messageId }, truncateAt: idx });
  }, []);

  const launchCodeFromChat = (text: string) => {
    const bridge = desktopBridge();
    if (bridge?.openCodeTask) void bridge.openCodeTask(text).then(result => { if (!result?.ok) setRestoredInput(text); }).catch(() => setRestoredInput(text));
    else openCode();
  };
  const handleSend = (content: string, files: any[] = [], options?: WorkSendOptions) => {
    const trimmed = content.trim();
    if (!trimmed && (!files || files.length === 0)) return false;
    const finalContent = trimmed || (files.some((f: any) => f.is_image || (f.mime_type || '').startsWith('image/')) ? 'Describe o analiza esta imagen' : 'Analiza los archivos adjuntos');
    if (!files.length && !options?.rewind && launchIntent(trimmed) === 'code') { launchCodeFromChat(trimmed); return true; }
    if (isStreamingRef.current || remoteGenDetailRef.current?.status === 'generating') return false;
    const turnModel = options?.model || model;
    if (options?.model) setModel(options.model);
    if (options?.effort) {
      setEffortState(options.effort);
      try { localStorage.setItem((turnModel === 'gas' || turnModel === 'fast') && gas55Live() ? 'deiza:effort:gas55' : 'deiza:effort', options.effort); } catch {}
    }
    isStreamingRef.current = true; // Lock immediately — before any async work
    setStreamingThinkingSteps([]);
    remoteGenDetailRef.current = null;
    setRemoteGenDetail(null);
    if (isDemoMode && demoMessageCount >= DEMO_MAX_MESSAGES) {
      isStreamingRef.current = false;
      toast.error(
        t('ws.demo.limit', { count: DEMO_MAX_MESSAGES }),
        {
          action: { label: t('auth.signup'), onClick: () => navigate('/login') },
          duration: 9000,
        }
      );
      return false;
    }

    const userMessage: Message = {
      id: Date.now(),
      role: 'user',
      content: finalContent,
      attachedFiles: files.length > 0 ? files.map(f => ({
        name: f.name,
        mime_type: f.mime_type,
        is_image: f.is_image,
        raw_bytes: f.raw_bytes,
      })) : undefined,
    };
    const streamingId = Date.now() + 1;
    streamingMsgIdRef.current = streamingId;
    const abortController = new AbortController();
    abortControllerRef.current = abortController;
    lastUserMessageRef.current = finalContent;
    try { localStorage.removeItem('deiza:composer_draft'); } catch {}
    setRestoredInput('');
    streamingRawContentRef.current = '';
    autoArtifactOpenedRef.current = false;
    streamingArtifactRef.current = null;
    if ((model === 'gas' || model === 'fast') && files.some(f => f.is_image || (f.mime_type || '').startsWith('image/'))) {
      toast.info(t('ws.img.upgrade'));
    }
    // Glide to the new message when the user sends
    scrollIntentRef.current = 'send';
    userScrolledUpRef.current = false;
    isNearBottomRef.current = true;
    // rewind v1: an edit or regenerate cuts the local thread where the server will cut it
    const cutAt = options?.truncateAt;
    const keepsUser = options?.rewind?.regenerate_of !== undefined;
    setMessages(prev => {
      const base = cutAt !== undefined ? prev.slice(0, cutAt) : prev;
      return keepsUser ? base : [...base, userMessage];
    });
    setIsLoading(true);

    if (isDemoMode) {
      // Pro bloqueado en demo
      if (model === 'pro') {
        setMessages(prev => [...prev, {
          id: streamingId, role: 'assistant',
          content: t('ws.demo.pro'),
        }]);
        setIsLoading(false);
        streamingMsgIdRef.current = null;
        return;
      }

      // Streaming demo
      const demoHistory = messages.map(m => ({ role: m.role, content: m.content }));
      // Add empty streaming message
      setMessages(prev => [...prev, { id: streamingId, role: 'assistant', content: '' }]);
    if (workMode || modePref !== 'chat') workPanelDismissedRef.current = false;

      cancelStreamRef.current = api.streamDemoMessage(
        content, demoHistory, language,
        (chunk) => { handleStreamChunk(chunk, streamingId); },
        (artifact) => {
          // Flush any pending throttled content update
          if (streamingThrottleRef.current) {
            clearTimeout(streamingThrottleRef.current);
            streamingThrottleRef.current = null;
          }
          const rawContent = streamingRawContentRef.current;
          // Strip code blocks from final content so DB stores clean text (no raw HTML dump)
          const extracted = extractStreamingCode(rawContent);
          const finalContent = extracted
            ? extracted.textBefore + (extracted.textAfter ? '\n\n' + extracted.textAfter : '')
            : rawContent;
          // Fall back to streaming-detected artifact if backend sends none
          const finalArtifact = artifact || streamingArtifactRef.current || undefined;
          setMessages(prev => prev.map(m =>
            m.id === streamingId ? { ...m, content: finalContent || m.content, artifact: finalArtifact } : m
          ));
          // Auto-open artifact panel when artifact arrives (images render inline instead;
          // file-download artifacts like .pptx just show their download card)
          if (finalArtifact && finalArtifact.type !== 'image' && finalArtifact.type !== 'question' && !finalArtifact.name?.endsWith('.question') && finalArtifact.content) {
            setActiveArtifact(finalArtifact);
            setArtifactOpen(true);
            setArtifactHistory(prev => [...prev, finalArtifact]);
            setArtifactHistoryIndex(prev => prev + 1);
          }
          isStreamingRef.current = false;
          nativeHaptic('light');
          setIsLoading(false);
          streamingMsgIdRef.current = null;
          if (demoMessageCount + 1 >= DEMO_MAX_MESSAGES) {
            toast.info(
              t('ws.demo.limit.used', { count: DEMO_MAX_MESSAGES }),
              {
                action: { label: t('auth.signup'), onClick: () => navigate('/login') },
                duration: 9000,
              }
            );
          }
        },
        (err) => {
          nativeHaptic('error');
          toast.error(apiErrorMessage({ code: err, message: '' }, t, t('error.send')));
          setMessages(prev => prev.filter(m => m.id !== streamingId && m.id !== userMessage.id));
          isStreamingRef.current = false;
          setIsLoading(false);
          streamingMsgIdRef.current = null;
        },
        files,
        (images) => {
          setMessages(prev => prev.map(m =>
            m.id === streamingId ? { ...m, images } : m
          ));
        },
        (sources) => {
          setMessages(prev => prev.map(m =>
            m.id === streamingId ? { ...m, sources } : m
          ));
        },
        model
      );
      return;
    }

    // Authenticated streaming — check plan limits first
    if (planUsage?.exhausted && planUsage?.state !== 'grace') {
      nativeHaptic('warning');
      toast.error(
        t('ws.err.limit'),
        {
          action: { label: t('ws.plan.viewplans'), onClick: () => navigate('/plans') },
          duration: 8000,
        }
      );
      isStreamingRef.current = false;
      setMessages(prev => prev.filter(m => m.id !== userMessage.id));
      if (cutAt !== undefined) void refreshCurrentMessages();  // nothing was rewound on the server
      setIsLoading(false);
      return;
    }

    setMessages(prev => [...prev, { id: streamingId, role: 'assistant', content: '' }]);
    if (workMode || modePref !== 'chat') workPanelDismissedRef.current = false;

    // Mark this chat as actively processing (sidebar spinner)
    if (currentChatId) markProcessing(currentChatId, true);
    streamChatIdRef.current = currentChatId ?? null;
    streamLocalRef.current = false;
    streamVisibleRef.current = true;
    cancelStreamRef.current = api.streamMessage(
      content, currentChatId, turnModel, language,
      (chunk) => { handleStreamChunk(chunk, streamingId); },
      (newChatId, artifact, msgId) => {
        // Cancel any pending throttled update and flush final content immediately.
        // Without this, short responses (<50ms total) have their content lost because
        // the throttle fires AFTER onDone changes the message ID, so m.id no longer matches.
        if (streamingThrottleRef.current) {
          clearTimeout(streamingThrottleRef.current);
          streamingThrottleRef.current = null;
        }
        const rawContent = streamingRawContentRef.current;
        // Strip code blocks from final content so DB stores clean text (no raw HTML dump)
        const extracted = extractStreamingCode(rawContent);
        const finalContent = extracted
          ? extracted.textBefore + (extracted.textAfter ? '\n\n' + extracted.textAfter : '')
          : rawContent;
        // Fall back to streaming-detected artifact if backend sends none
        const finalArtifact = artifact || streamingArtifactRef.current || undefined;
        setMessages(prev => prev.map(m =>
          m.id === streamingId
            ? { ...m, id: msgId || streamingId, content: finalContent || m.content, artifact: finalArtifact, imagePending: undefined }
            : m
        ));
        if (streamLocalRef.current && finalContent) workSay(currentChatId || newChatId, { kind: 'say', text: finalContent });
        if (!streamVisibleRef.current) {
          streamVisibleRef.current = true;
          if (currentChatIdRef.current === (currentChatId || newChatId)) void refreshCurrentMessages();
        }
        streamChatIdRef.current = null;
        streamLocalRef.current = false;
        // Auto-open artifact panel when artifact arrives (images render inline + lightbox instead;
        // file-download artifacts like .pptx just show their download card)
        if (finalArtifact && finalArtifact.type !== 'image' && finalArtifact.type !== 'question' && !finalArtifact.name?.endsWith('.question') && finalArtifact.content) {
          setActiveArtifact(finalArtifact);
          setArtifactOpen(true);
          setArtifactHistory(prev => [...prev, finalArtifact]);
          setArtifactHistoryIndex(prev => prev + 1);
        }
        const finalChatId = currentChatId || newChatId;
        if (!currentChatId) {
          setCurrentChatId(newChatId);
          // Persist new chat in URL too
          setSearchParams({ chat: String(newChatId) });
          // Auto-name the chat if it's the first message
          if (messages.length === 0) {
            autoNameChat(newChatId, content);
          }
        }
        // Bump this chat to the top locally so the sidebar updates instantly
        if (finalChatId) {
          setChats(prev => {
            const idx = prev.findIndex(c => c.id === finalChatId);
            if (idx < 0) return prev;
            const updated = { ...prev[idx], message_count: prev[idx].message_count + 2 };
            return [updated, ...prev.slice(0, idx), ...prev.slice(idx + 1)];
          });
          // Only mark as seen if the user is still on this chat (else the red dot should appear)
          if (currentChatIdRef.current === finalChatId) {
            markChatSeen(finalChatId, ((chats.find(c => c.id === finalChatId)?.message_count) ?? 0) + 2);
          }
          // Clear processing spinner
          markProcessing(finalChatId, false);
        }
        // Refresh from server to get accurate counts + ordering
        loadChats();
        if (activeProjectId) loadProjects();
        lastLocalDoneRef.current = Date.now();
        isStreamingRef.current = false;
        setIsLoading(false);
        streamingMsgIdRef.current = null;
        nativeHaptic('light');
      },
      (err) => {
        const errChatId = currentChatIdRef.current;
        if (errChatId && (err === 'stream_timeout' || err === 'stream_interrupted')) {
          // Connection lost mid-answer: the server is still working (or already saved the
          // message). Show live progress / the final message instead of an error.
          if (streamingThrottleRef.current) {
            clearTimeout(streamingThrottleRef.current);
            streamingThrottleRef.current = null;
          }
          isStreamingRef.current = false;
          setIsLoading(false);
          streamingMsgIdRef.current = null;
          lastLocalDoneRef.current = 0; // let the poller attach right away
          void recoverFromServer(errChatId, streamingId);
          return;
        }
        messageQueue.setPaused(true);
        nativeHaptic('error');
        // Clear processing spinner on error for the chat we were targeting
        if (errChatId) markProcessing(errChatId, false);
        // Handle plan / usage errors from backend
        // The backend now sends "KEY|MODEL|SECONDS" so we can be precise
        const p = (err || '').split('|');
        const errKey = p[0] || '';
        const secondPart = p[1] ? Number(p[1]) : NaN;
        const thirdPart = p[2] ? Number(p[2]) : NaN;
        const secsLeft = !isNaN(thirdPart) ? thirdPart : !isNaN(secondPart) ? secondPart : undefined;
        const modelRaw = !isNaN(thirdPart) ? p[1] : (!isNaN(secondPart) ? undefined : p[1]);
        const fmtLeft = (s?: number) => {
          if (!s || s <= 0) return '';
          const m = Math.ceil(s / 60);
          if (m < 60) return `${m} min`;
          return `${Math.floor(m / 60)}h ${(m % 60) < 10 ? '0' : ''}${m % 60}m`;
        };
        const tierLabel = model === 'ultra' || model === 'solid' ? 'Ultra' : (model === 'pro' || model === 'liquid' ? 'Pro' : 'Fast');
        let errMsg: string | null = null;
        if (errKey === 'model_sublimit') {
          const subName = modelRaw === 'plasma' ? 'Plasma 1.0' : modelRaw === 'solid5' ? 'Solid 5' : modelRaw === 'ultra' || modelRaw === 'solid' ? solidName() : modelRaw === 'liquid51' ? legacyLiquidName() : modelRaw === 'pro' || modelRaw === 'liquid' ? liquidName()
            : modelRaw === 'design' || modelRaw === 'image' ? 'DZ Image' : modelRaw === 'code' ? 'Deiza Code' : model === 'gas45' ? 'Gas 4.5' : gasName();
          errMsg = t('ws.err.sublimit', { model: subName, plan: userPlan, time: fmtLeft(secsLeft) });
        } else if (errKey === 'usage_limit' || err?.includes('429')) {
          errMsg = t('ws.err.usage', { plan: userPlan, time: fmtLeft(secsLeft) });
          if (userPlan === 'free') {
            errMsg += '\n\n💡 [Ver planes Friend y Signet](/plans)';
          }
        }
        if (errMsg) {
          setMessages(prev => [...prev.filter(m => m.id !== streamingId), {
            id: Date.now(),
            role: 'assistant',
            content: errMsg,
          }]);
          loadPlanData();
        } else if (err?.includes('plan_required') || err?.includes('403')) {
          setMessages(prev => [...prev.filter(m => m.id !== streamingId), {
            id: Date.now(),
            role: 'assistant',
            content: t('ws.err.plan', { model: `DZ-${tierLabel}`, plan: userPlan }),
          }]);
        } else {
          const userFriendly = err && /^[a-z_]+$/.test(err)
            ? apiErrorMessage({ code: err, message: '' }, t, t('ws.err.unavailable'))
            : (err && !/upstream|DZ-8 error/.test(err)) ? err : t('ws.err.unavailable');
          // Keep the user's message in the thread and offer a one-tap retry
          setMessages(prev => {
            const progress = prev.find(m => m.id === streamingId)?.work;
            return [
              ...prev.filter(m => m.id !== streamingId),
              { id: Date.now(), role: 'assistant', content: userFriendly, error: true, retryOf: finalContent, retryFiles: files,
                work: progress ? applyWorkEvent(progress, { type: 'state', status: progress.status === 'cancelled' ? 'cancelled' : 'interrupted', reason: progress.reason || 'connection' }) : undefined },
            ];
          });
        }
        lastLocalDoneRef.current = Date.now();
        isStreamingRef.current = false;
        setIsLoading(false);
        streamingMsgIdRef.current = null;
      },
      files,
      (step: string) => {
        setStreamingThinkingSteps(prev => [...prev, step]);
        if (streamLocalRef.current) workSay(streamChatIdRef.current || currentChatIdRef.current, { kind: 'status', text: step });
      },
      (rawImages) => {
        // Map backend {title} field to {alt} expected by WebImageGrid
        const images = (rawImages as any[]).map((img: any) => ({
          url: img.url || '',
          alt: img.alt || img.title || '',
          source: img.source || '',
          caption: img.caption,
        }));
        setMessages(prev => prev.map(m =>
          m.id === streamingId ? { ...m, images } : m
        ));
      },
      options?.mode || (modePref === 'chat' ? undefined : modePref),
      undefined,  // agentType
      (sources) => {
        setMessages(prev => prev.map(m =>
          m.id === streamingId ? { ...m, sources } : m
        ));
      },
      currentChatId ? undefined : activeProjectId,  // link new chats to the active project
      (newId) => {
        // A brand-new chat: bind it to the URL right away so an F5 mid-answer restores this
        // thread (and the background-generation poller can attach) instead of an empty screen.
        messageQueue.bind(newId);
        currentChatIdRef.current = newId;
        streamChatIdRef.current = newId;
        setCurrentChatId(newId);
        setSearchParams({ chat: String(newId) }, { replace: true });
        try { localStorage.setItem('deiza:activeChatId', String(newId)); } catch {}
        markProcessing(newId, true);
        void loadChats();
      },
      (handoff) => {
        setMessages(prev => prev.map(m =>
          m.id === streamingId ? { ...m, handoff } : m
        ));
      },
      (ev) => {
        setWorkMode(true);  // the answer went through Work: show its panel and trace
        if (ev?.type === 'local_browser') { streamLocalRef.current = true; void runLocalBrowser(ev); return; }
        if (hasLocalBrowser()) {
          const cid = streamChatIdRef.current || currentChatIdRef.current;
          if (ev?.type === 'step' && ev.status === 'run' && !String(ev.tool || '').startsWith('browser_') && ev.tool !== 'update_plan') {
            workSay(cid, { kind: 'action', text: `${ev.label || ''}${ev.detail ? ' · ' + ev.detail : ''}` });
          } else if (ev?.type === 'note' && ev.text) workSay(cid, { kind: 'say', text: ev.text });
          else if (ev?.type === 'plan' && Array.isArray(ev.items)) {
            const next = ev.items.find((x: any) => !x.done);
            if (next?.text) workSay(cid, { kind: 'status', text: next.text });
          }
        }
        if (ev?.type === 'shot') {
          if (ev.img) setWorkShot({ img: ev.img, url: ev.url || '', title: ev.title, pointer: ev.pointer });
          // With the browser on this computer the page is already on screen: no side panel needed.
          if (!isMobile && !workPanelDismissedRef.current && !hasLocalBrowser()) setWorkPanelOpen(true);
        }
        if (ev?.type === 'shot' && !ev.url) return;
        setMessages(prev => prev.map(m =>
          m.id === streamingId ? { ...m, work: applyWorkEvent(m.work, ev) } : m
        ));
      },
      (pending) => {
        // image forge v1: the image's shape is known; its frame starts painting right away
        setMessages(prev => prev.map(m =>
          m.id === streamingId ? { ...m, imagePending: { aspect: pending.aspect, started: pending.started } } : m
        ));
      },
      options?.rewind,
    );
    // Refresh usage after message
    setTimeout(() => loadPlanData(), 3000);
    // Update persistent memory from this conversation (best-effort, async)
    if (currentChatId) {
      const memoryMessages = [
        ...messages,
        { role: 'user' as const, content: content },
        { role: 'assistant' as const, content: '' },
      ];
      void extractAndStoreMemory(memoryMessages, currentChatId, language);
    }
    return true;
  };

  handleSendRef.current = handleSend;

  // image forge v1: leaving a chat while its answer streams hands it to the server (it keeps
  // generating and saves the result); back on that chat, the background poller shows it live.
  // Keeping the old stream attached made its updates land nowhere and hid images on their way.
  const detachLocalStream = useCallback((nextChatId: number | null) => {
    if (!isStreamingRef.current) return;
    if (nextChatId != null && streamChatIdRef.current === nextChatId) return;
    if (cancelStreamRef.current) { cancelStreamRef.current(); cancelStreamRef.current = null; }
    if (streamingThrottleRef.current) { clearTimeout(streamingThrottleRef.current); streamingThrottleRef.current = null; }
    isStreamingRef.current = false;
    streamingMsgIdRef.current = null;
    streamChatIdRef.current = null;
    streamLocalRef.current = false;
    streamVisibleRef.current = true;
    lastLocalDoneRef.current = 0;
    setIsLoading(false);
    setStreamingThinkingSteps([]);
  }, []);

  // local browser v1: Work's agent asked this computer's browser for an action; run it and answer.
  const localBrowserResults = useRef(new Map<string, { result: Promise<any>; replying?: Promise<void>; at: number }>());
  const runLocalBrowser = useCallback(async (ev: any) => {
    const bridge = (window as any).deizaDesktop;
    const chatId = Number(ev?.chat_id);
    if (!bridge?.workBrowser || !chatId || !ev?.id) return;
    const key = `${chatId}:${ev.id}`;
    const cache = localBrowserResults.current;
    for (const [id, entry] of cache) if (Date.now() - entry.at > 180000) cache.delete(id);
    let entry = cache.get(key);
    if (!entry) {
      const result = Promise.resolve().then(() => bridge.workBrowser({ chatId, requestId: ev.id, action: ev.action, args: ev.args || {} }))
        .catch((e: any) => ({ error: String(e?.message || e || 'local browser error').slice(0, 300) }));
      entry = { result, at: Date.now() };
      cache.set(key, entry);
    }
    if (entry.replying) return entry.replying;
    const current = entry;
    current.replying = current.result.then(result => api.workLocalResult(chatId, ev.id, result || { error: 'no answer' }))
      .catch(() => { /* Keep the result: poll retries delivery, never repeats a click or submit. */ })
      .finally(() => { current.replying = undefined; });
    return current.replying;
  }, []);

  // Local browser commands also arrive while another chat is open or the web view is hidden.
  useEffect(() => {
    if (!isAuthenticated || isDemoMode || !hasLocalBrowser()) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    let lastStatusAt = 0;
    const knownChats = new Set<number>();
    const tick = async () => {
      try {
        const pending = await api.workLocalPending();
        if (alive) for (const ev of pending.requests || []) { knownChats.add(Number(ev.chat_id)); void runLocalBrowser(ev); }
        // An off-screen browser still needs its running/stopped state after its last action.
        if (alive && Date.now() - lastStatusAt > 5000) {
          lastStatusAt = Date.now();
          const gens = await api.getGenerations();
          if (alive) for (const id of knownChats) {
            const running = !!gens[String(id)] || (streamChatIdRef.current === id && isStreamingRef.current);
            try { (window as any).deizaDesktop?.workState?.(id, { running }); } catch { /* app closed */ }
          }
        }
      } catch { /* Network recovery continues on the next poll. */ }
      if (alive) timer = setTimeout(tick, 1500);
    };
    void tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [isAuthenticated, isDemoMode, runLocalBrowser]);

  // work continuity v1: what you write while Work runs goes into the job (read at its next step).
  const workSay = useCallback((chatId: number | null | undefined, item: { kind: string; text: string }) => {
    const bridge = (window as any).deizaDesktop;
    if (!chatId || !item?.text || typeof bridge?.workSay !== 'function') return;
    try { bridge.workSay(chatId, { kind: item.kind, text: String(item.text).slice(0, 500) }); } catch { /* app closed */ }
  }, []);
  const acknowledgeWorkSend = useCallback((options: WorkSendOptions, result: Record<string, unknown>) => {
    if (!options.requestId) return;
    try { (window as any).deizaDesktop?.workSteerResult?.(options.requestId, result); } catch { /* app closed */ }
  }, []);
  const handleSteer = useCallback(async (text: string, target?: number, rawOptions?: WorkSendOptions) => {
    const options = rawOptions ? workSendOptions(rawOptions) : {};
    const cid = target || currentChatIdRef.current;
    if (!cid) { acknowledgeWorkSend(options, { ok: false, error: t('ws.err.unavailable') }); return false; }
    const onScreen = cid === currentChatIdRef.current;
    const tmpId = Date.now();
    if (onScreen) {
      setMessages(prev => {
        const i = prev.findIndex(m => m.id === streamingMsgIdRef.current);
        const um: Message = { id: tmpId, role: 'user', content: text, steer: true };
        return i < 0 ? [...prev, um] : [...prev.slice(0, i), um, ...prev.slice(i)];
      });
      scrollIntentRef.current = 'send';
    }
    try {
      const r = await api.workSteer(cid, text);
      const stillOnScreen = cid === currentChatIdRef.current;
      if (r?.idle) {
        // The job had just finished: the message becomes a normal one.
        if (stillOnScreen) {
          setMessages(prev => prev.filter(m => m.id !== tmpId));
          const accepted = handleSendRef.current?.(text, [], options) === true;
          acknowledgeWorkSend(options, { ok: accepted, idle: true, ...(!accepted ? { error: t('ws.err.unavailable') } : {}) });
          return accepted;
        }
        await handleChatSelectRef.current?.(cid);
        if (currentChatIdRef.current !== cid) throw new Error('chat_unavailable');
        setPendingBrowserSend({ chatId: cid, text, options });
        return true;
      }
      if (!options.requestId) workSay(cid, { kind: 'user', text });
      if (options.model) { if (stillOnScreen) setModelState(options.model); try { localStorage.setItem(`deiza_model_${cid}`, options.model); } catch {} }
      if (options.effort) setEffort(options.effort);
      acknowledgeWorkSend(options, { ok: true, queued: true });
      return true;
    } catch {
      if (cid === currentChatIdRef.current) { setMessages(prev => prev.filter(m => m.id !== tmpId)); setRestoredInput(text); }
      toast.error(t('ws.err.unavailable'));
      acknowledgeWorkSend(options, { ok: false, error: t('ws.err.unavailable') });
      return false;
    }
  }, [t, workSay, acknowledgeWorkSend]);
  useEffect(() => {
    const bridge = (window as any).deizaDesktop;
    if (typeof bridge?.onWorkSteer !== 'function') return;
    return bridge.onWorkSteer((chatId: number, text: string, options?: WorkSendOptions) => { void handleSteer(text, chatId, options); });
  }, [handleSteer]);
  useEffect(() => {
    if (!currentChatId) return;
    try { (window as any).deizaDesktop?.workState?.(currentChatId, { running: isLoading || !!remoteGenDetail, model, effort }); } catch { /* app closed */ }
  }, [currentChatId, isLoading, remoteGenDetail, model, effort]);

  const handleStop = useCallback(() => {
    messageQueue.setPaused(true);
    // Also abort a server-side generation for this chat (covers the case where
    // we're watching a background task started elsewhere / on this device)
    if (currentChatIdRef.current) {
      api.cancelGeneration(currentChatIdRef.current);
      remoteGenDetailRef.current = null;
      setRemoteGenDetail(null);
    }
    // Cancel the stream
    if (cancelStreamRef.current) {
      cancelStreamRef.current();
      cancelStreamRef.current = null;
    }
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    // Clear any pending throttled render
    if (streamingThrottleRef.current) {
      clearTimeout(streamingThrottleRef.current);
      streamingThrottleRef.current = null;
    }
    pendingStreamUpdateRef.current = null;
    // Keep the user's message and whatever Deiza had written (the server saves the
    // same partial answer): nothing vanishes when you press Stop.
    const partial = streamingRawContentRef.current;
    const sid = streamingMsgIdRef.current;
    setMessages(prev => {
      const next = [...prev];
      const last = next[next.length - 1];
      if (last && last.role === 'assistant' && (last.id === sid || !last.content)) {
        const codeStart = partial.indexOf('```');
        const shown = (codeStart >= 0 ? partial.substring(0, codeStart) : partial).trim();
        if (shown || last.work) next[next.length - 1] = { ...last, content: shown, artifact: streamingArtifactRef.current || last.artifact, stopped: true,
          work: last.work ? applyWorkEvent(last.work, { type: 'state', status: 'cancelled', reason: 'cancelled' }) : undefined };
        else next.pop();
      }
      return next;
    });
    lastUserMessageRef.current = '';
    isStreamingRef.current = false;
    setIsLoading(false);
    streamingMsgIdRef.current = null;
    nativeHaptic('rigid');
    if (currentChatIdRef.current) { markProcessing(currentChatIdRef.current, false); setTimeout(() => { void loadChats(); }, 1500); }
  }, [loadChats, markProcessing]);
  handleStopRef.current = handleStop;

  const enqueueMessage = (text: string, files: any[] = []) => {
    if (!files.length && launchIntent(text) === 'code') { launchCodeFromChat(text); return true; }
    const accepted = messageQueue.add({ chatId: currentChatIdRef.current, text, files, model, effort, mode: modePref });
    if (!accepted) toast.error(t('queue.limit'));
    return accepted;
  };
  const sendQueuedNow = async (item: QueuedTurn) => {
    if (dispatchingQueueRef.current || item.chatId !== (currentChatIdRef.current || null)) return false;
    dispatchingQueueRef.current = true;
    messageQueue.setPaused(true);
    try {
      const detail = await api.getGeneration(item.chatId || 0);
      const activeWork = detail?.status === 'generating' && detail.mode === 'work';
      if (activeWork && !item.files.length) {
        const sent = await handleSteer(item.text);
        if (sent) messageQueue.remove(item.id);
        return sent;
      }
      if (isStreamingRef.current || isLoading || detail?.status === 'generating') {
        handleStop();
        queueWaitUntilRef.current = Date.now() + 1500;
      }
      messageQueue.first(item.id);
      messageQueue.setPaused(false);
      return true;
    } catch {
      toast.error(t('queue.failed'));
      return false;
    } finally { dispatchingQueueRef.current = false; }
  };
  const immediateMessage = async (text: string, files: any[] = []) => {
    if (!files.length && launchIntent(text) === 'code') { launchCodeFromChat(text); return true; }
    const accepted = enqueueMessage(text, files);
    if (!accepted) return false;
    const item = messageQueue.itemsRef.current[messageQueue.itemsRef.current.length - 1];
    return item ? sendQueuedNow(item) : false;
  };
  // Dispatch only while this chat is visible. A restored queue starts paused, and errors/Stop pause it.
  useEffect(() => {
    if (messageQueue.paused || isLoading || remoteGenDetail || restoringChat || !isAuthenticated || isDemoMode) return;
    const cid = currentChatId ?? null;
    const item = messageQueue.items.find(v => v.chatId === cid);
    if (!item || dispatchingQueueRef.current) return;
    let alive = true;
    const timer = setTimeout(async () => {
      if (!alive || isStreamingRef.current || currentChatIdRef.current !== cid || dispatchingQueueRef.current) return;
      dispatchingQueueRef.current = true;
      try {
        // A failed status request must never be mistaken for an idle server.
        if (cid) {
          const response = await fetch(`${API_URL}/api/chats/${cid}/gen`, { credentials: 'include', headers: authHeaders() });
          if (!response.ok) throw new Error('status_unavailable');
          const detail = await response.json();
          if (detail.status === 'generating') { remoteGenDetailRef.current = detail; setRemoteGenDetail(detail); return; }
        }
        if (!alive || currentChatIdRef.current !== cid) return;
        if (handleSendRef.current?.(item.text, item.files, { model: item.model, effort: item.effort, mode: item.mode }) === true) {
          messageQueue.remove(item.id);
        } else messageQueue.setPaused(true);
      } catch { messageQueue.setPaused(true); toast.error(t('queue.failed')); }
      finally { dispatchingQueueRef.current = false; }
    }, Math.max(350, queueWaitUntilRef.current - Date.now()));
    return () => { alive = false; clearTimeout(timer); };
  }, [messageQueue.items, messageQueue.paused, isLoading, remoteGenDetail, restoringChat, currentChatId, isAuthenticated, isDemoMode]);

  // Read-only conversation sharing (frozen snapshots)
  const handleShareChat = async () => {
    if (!currentChatId) return;
    haptic('light');
    try {
      const res = await api.createShare({ chat_id: currentChatId });
      if (res?.url) {
        if (isNative()) { await shareText(res.url, res.url, chats.find(c => c.id === currentChatId)?.title); }
        else { await navigator.clipboard.writeText(res.url); toast.success(t('ws.share.copied')); }
      }
    } catch (e) { nativeHaptic('error'); toast.error(apiErrorMessage(e, t, t('ws.share.error'))); }
  };

  const handleShareMessage = async (msgId: number) => {
    haptic('light');
    try {
      const res = await api.createShare({ message_id: msgId });
      if (res?.url) {
        if (isNative()) { await shareText(res.url, res.url); }
        else { await navigator.clipboard.writeText(res.url); toast.success(t('ws.share.copied')); }
      }
    } catch (e) { nativeHaptic('error'); toast.error(apiErrorMessage(e, t, t('ws.share.error'))); }
  };

  const handleArtifactClick = (artifact: { name: string; type: string; content?: string }) => {
    haptic('light');
    setActiveArtifact(artifact);
    setArtifactOpen(true);
    setArtifactHistory(prev => {
      const alreadyIn = prev.some(a => a.name === artifact.name && a.content === artifact.content);
      if (alreadyIn) {
        const idx = prev.findIndex(a => a.name === artifact.name && a.content === artifact.content);
        setArtifactHistoryIndex(idx);
        return prev;
      }
      const next = [...prev, artifact];
      setArtifactHistoryIndex(next.length - 1);
      return next;
    });
  };

  // Artifact history navigation
  const handleArtifactPrev = () => {
    const idx = artifactHistoryIndex - 1;
    if (idx >= 0 && artifactHistory[idx]) {
      setArtifactHistoryIndex(idx);
      setActiveArtifact(artifactHistory[idx]);
    }
  };

  const handleArtifactNext = () => {
    const idx = artifactHistoryIndex + 1;
    if (idx < artifactHistory.length && artifactHistory[idx]) {
      setArtifactHistoryIndex(idx);
      setActiveArtifact(artifactHistory[idx]);
    }
  };

  // local browser v1: "Detener" in the desktop browser's toolbar stops the Work job driving it.
  useEffect(() => {
    const bridge = (window as any).deizaDesktop;
    if (typeof bridge?.onWorkStop !== 'function') return;
    return bridge.onWorkStop((chatId: number) => {
      if (currentChatIdRef.current === chatId && isStreamingRef.current) handleStop();
      else api.cancelGeneration(chatId);
    });
  }, [handleStop]);

  const handleLogout = async () => {
    try { await logout(); navigate(isNative() ? '/login' : '/'); }
    catch { toast.error(t('workspace.logout')); }
  };

  const handleNewChat = () => {
    haptic('light');
    detachLocalStream(null);
    try { localStorage.removeItem('deiza:activeChatId'); } catch {}
    currentChatIdRef.current = null;
    remoteGenDetailRef.current = null;
    setRemoteGenDetail(null);
    showedRemoteRef.current = false;
    setModel('liquid');
    setMessages([]);
    setCurrentChatId(undefined);
    setActiveProjectId(null);
    setSearchParams({});
    setArtifactOpen(false);
    setActiveArtifact(null);
    setArtifactHistory([]);
    setArtifactHistoryIndex(-1);
    setRestoredInput('');
    setWorkShot(null);
    setWorkPanelOpen(false);
    setWorkMode(false);
    if (isMobile) setSidebarOpen(false);
  };
  handleNewChatRef.current = handleNewChat;
  const changeMode = (next: ChatMode) => {
    setModePrefState(next);
    try { localStorage.setItem('deiza:mode', next); } catch {}
    const goingWork = next === 'work';
    // Work reads screenshots and photos: it runs on Liquid or Solid (the backend upgrades Gas anyway)
    if (goingWork && model === 'gas') setModel('liquid');
  };

  // ── Projects ──
  const loadProjects = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const res = await api.getProjects();
      setProjects(Array.isArray(res?.projects) ? res.projects : []);
    } catch { /* silent */ }
  }, [isAuthenticated]);

  useEffect(() => { loadProjects(); }, [loadProjects]);

  /** Start a fresh chat linked to a project */
  const startProjectChat = (pid: number) => {
    setModel('liquid');
    setMessages([]);
    setCurrentChatId(undefined);
    setActiveProjectId(pid);
    setArtifactOpen(false);
    setActiveArtifact(null);
    setArtifactHistory([]);
    setArtifactHistoryIndex(-1);
    if (isMobile) setSidebarOpen(false);
  };

  const handleCreateProject = async () => {
    const nm = newProjectName.trim();
    if (!nm) { setCreatingProject(false); return; }
    try {
      const res = await api.createProject(nm);
      setProjects(prev => [res.project, ...prev]);
      setNewProjectName('');
      setCreatingProject(false);
      setProjectPanelId(res.project.id);
    } catch (e: any) {
      setCreatingProject(false);
      setNewProjectName('');
      if ((e?.message || '').includes('project_limit') || (e?.message || '').includes('403')) {
        toast.error(
          t('ws.err.projectlimit'),
          { action: { label: t('ws.plan.viewplans'), onClick: () => navigate('/plans') }, duration: 7000 }
        );
      } else {
        toast.error(t('ws.err.createproject'));
      }
    }
  };

  // Header logo click: demo → landing, logged → new chat
  const handleLogoClick = () => {
    if (isDemoMode) navigate('/');
    else handleNewChat();
  };

  const handleChatSelect = async (chatId: number) => {
    if (chatId === currentChatId && messages.length > 0) { if (isMobile) setSidebarOpen(false); return; }
    haptic('selection');
    detachLocalStream(chatId);
    // The live view belonged to the chat we leave; the new one is checked below.
    if (chatId !== currentChatIdRef.current) {
      remoteGenDetailRef.current = null;
      setRemoteGenDetail(null);
      showedRemoteRef.current = false;
    }
    if (isMobile) setSidebarOpen(false);
    setRestoredInput('');
    // Persist chat in URL and localStorage so F5 / refresh stays on this chat
    currentChatIdRef.current = chatId;
    setCurrentChatId(chatId);
    setSearchParams({ chat: String(chatId) });
    try { localStorage.setItem('deiza:activeChatId', String(chatId)); } catch {}
    try {
      const response = await api.getChatMessages(chatId);
      // Another chat was picked while this one was loading
      if (currentChatIdRef.current !== chatId) return;
      setCurrentChatId(chatId);
      // Restore the model that was last used in this chat
      const savedModel = localStorage.getItem(`deiza_model_${chatId}`) as ModelKey | null;
      if (savedModel && ['gas', 'gas45', 'liquid', 'plasma', 'solid', 'liquid51', 'solid5'].includes(savedModel)) {
        setModelState(savedModel);
      }
      setActiveProjectId(chats.find(c => c.id === chatId)?.project_id ?? null);
      const mapped = response.messages.map((msg: any) => {
        const persisted = (msg.artifact && typeof msg.artifact === 'object' && msg.artifact.name)
          ? msg.artifact : null;
        const extracted = persisted ? null : _extractArtifactFromContent(msg.content || '');
        return {
          id: msg.id, role: msg.role, content: msg.content,
          artifact: persisted || extracted || undefined,
          // Restore attached photos that the user originally sent
          attachedFiles: Array.isArray(msg.attachments) && msg.attachments.length > 0
            ? msg.attachments : undefined,
          // Restore web search sources + images so they survive reload
          sources: msg.meta?.sources?.length ? msg.meta.sources : undefined,
          images: msg.meta?.images?.length ? msg.meta.images : undefined,
          handoff: msg.meta?.handoff?.content ? msg.meta.handoff : undefined,
          work: workFromMeta(msg.meta?.work),
          fromHistory: true,
        };
      });
      scrollIntentRef.current = 'load';
      setMessages(mapped);
      setWorkMode((response as any).chat?.mode === 'work' || chats.find(c => c.id === chatId)?.mode === 'work');
      setWorkShot(null);
      setWorkPanelOpen(false);
      // Mark this chat as seen (clears the red dot)
      const chatRow = chats.find(c => c.id === chatId);
      if (chatRow) markChatSeen(chatId, chatRow.message_count);
      // Restore last artifact in the same render as the messages, so the layout settles once
      // Restore last artifact from this chat so the panel reopens and cards show
      // Check by name (not content) so it works even if content is large/lazy
      const msgsWithArtifact = mapped.filter(m => m.artifact?.name && !['image', 'pptx', 'video'].includes(m.artifact?.type || ''));
      if (msgsWithArtifact.length > 0) {
        const lastArt = msgsWithArtifact[msgsWithArtifact.length - 1].artifact!;
        setActiveArtifact(lastArt);
        // Build history from all unique artifacts in this chat
        const allArts = msgsWithArtifact.map(m => m.artifact!);
        setArtifactHistory(allArts);
        setArtifactHistoryIndex(allArts.length - 1);
        setArtifactOpen(true);
      } else {
        setArtifactOpen(false);
        setActiveArtifact(null);
        setArtifactHistory([]);
        setArtifactHistoryIndex(-1);
      }
      // Check if this chat is currently generating on server
      try {
        const detail = await api.getGeneration(chatId);
        if (currentChatIdRef.current === chatId && detail && detail.status === 'generating') {
          remoteGenDetailRef.current = detail;
          setRemoteGenDetail(detail);
          showedRemoteRef.current = true;
          markProcessing(chatId, true);
        }
      } catch {}
    } catch (e: any) {
      const errMsg = String(e?.message || '');
      if (errMsg.includes('not found') || errMsg.includes('404')) {
        try { localStorage.removeItem('deiza:activeChatId'); } catch {}
        currentChatIdRef.current = null;
        setCurrentChatId(undefined);
        setSearchParams(prev => {
          const next = new URLSearchParams(prev);
          next.delete('chat');
          return next;
        }, { replace: true });
        setMessages([]);
      } else {
        toast.error(apiErrorMessage(e, t, t('error.load')));
      }
    }
  };
  handleChatSelectRef.current = handleChatSelect;
  useEffect(() => {
    if (!pendingBrowserSend) return;
    setPendingBrowserSend(null);
    if (currentChatId !== pendingBrowserSend.chatId) {
      acknowledgeWorkSend(pendingBrowserSend.options, { ok: false, error: t('ws.err.unavailable') });
      return;
    }
    void handleSteer(pendingBrowserSend.text, pendingBrowserSend.chatId, pendingBrowserSend.options);
  }, [pendingBrowserSend, currentChatId, handleSteer, acknowledgeWorkSend, t]);

  /** Delete without confirm — used by the mobile action sheet (the sheet IS the confirmation) */
  const performDeleteChat = async (chatId: number) => {
    const chat = chats.find(c => c.id === chatId);
    const chatTitle = chat?.title || t('ws.err.thisconversation');
    try {
      await api.deleteChat(chatId);
      nativeHaptic('success');
      setChats(prev => prev.filter(c => c.id !== chatId));
      if (currentChatId === chatId) handleNewChat();
      toast.success(t('ws.deleted', { title: chatTitle }));
    } catch (e) {
      nativeHaptic('error');
      toast.error(apiErrorMessage(e, t, t('ws.err.deletechat')));
    }
  };

  // Opens the in-app confirm dialog; actual deletion runs in performDeleteChat
  const handleDeleteChat = (e: React.MouseEvent, chatId: number) => {
    e.stopPropagation();
    haptic('warning');
    setConfirmDeleteChatId(chatId);
  };

  const startEditTitle = (e: React.MouseEvent, chat: Chat) => {
    e.stopPropagation();
    setEditingChatId(chat.id);
    setEditingTitle(chat.title);
  };

  const saveEditTitle = async (chatId: number) => {
    if (!editingTitle.trim()) { setEditingChatId(null); return; }
    try {
      await api.renameChat(chatId, editingTitle.trim());
      setChats(prev => prev.map(c => c.id === chatId ? { ...c, title: editingTitle.trim() } : c));
    } catch { toast.error(t('ws.err.rename')); }
    setEditingChatId(null);
  };

  const performTogglePin = async (chatId: number) => {
    const chat = chats.find(c => c.id === chatId);
    const next = !chat?.pinned;
    haptic('light');
    try {
      await api.pinChat(chatId, next);
      setChats(prev => prev.map(c => c.id === chatId ? { ...c, pinned: next } : c));
    } catch {
      toast.error(t('ws.err.pin'));
    }
  };

  const toggleChatPin = (e: React.MouseEvent, chatId: number) => {
    e.stopPropagation();
    performTogglePin(chatId);
  };

  // Sidebar usage countdown label (monotonic deadline, refreshed by usageTick)
  const sidebarResetLabel = (() => {
    void usageTick;
    if (resetDeadlineRef.current <= 0) return null;
    const diff = resetDeadlineRef.current - performance.now();
    if (diff <= 0) return null;
    return countdownLabel(diff / 1000);
  })();

  // One greeting variant per visit (avoids re-rolling on every render)
  const [greetingSeed] = useState(() => Math.random());

  // Hooks must stay above the authLoading early-return below.
  const isEmptyThread = messages.length === 0 && !restoringChat && !remoteGenDetail;
  // Enable the composer's layout animation only around the hero → dock hand-off,
  // so sidebar/keyboard shifts later on don't make the composer spring around.
  const [dockAnim, setDockAnim] = useState(true);
  useEffect(() => {
    if (isEmptyThread) { setDockAnim(true); return; }
    const id = setTimeout(() => setDockAnim(false), 900);
    return () => clearTimeout(id);
  }, [isEmptyThread]);

  if (authLoading) return <DeizaLoader fullScreen language={language} />;

  const handleNameDialogClose = () => {
    if (user) localStorage.setItem(`deiza_name_set_${user.id}`, '1');
    setShowNameDialog(false);
  };

  const isEmpty = messages.length === 0 && !restoringChat && !remoteGenDetail;
  const firstName = isAuthenticated && user?.name ? user.name.split(' ')[0] : '';
  const isTouchDevice = typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches;
  const modKey = /mac/i.test(navigator.platform || '') ? '⌘' : 'Ctrl+';
  const greeting = firstName ? pickGreeting(t, firstName, greetingSeed) : t('workspace.empty.title');
  const native = isNative();

  /**
   * The conversation column (thread + composer). Shared by the full-width view
   * and the split view next to an artifact.
   *
   * Empty state: greeting + composer float around the vertical centre; the
   * bottom spacer collapses on the first message and the composer glides down
   * to its dock (framer `layout` animation).
   */
  const workSide = workMode && workPanelOpen && !!currentChatId && !workMax;
  const sidePanel = (artifactOpen || workSide) && !isMobile;
  const workFiles = messages.flatMap(m => m.work?.files || []);  // plain value: hooks cannot live after the early returns above
  const renderThread = (inPanel: boolean) => {
    // Thread text keeps 16 px side margins on phones; the composer card sits 12 px from the edges.
    const padX = inPanel ? 'px-4 sm:px-7' : 'px-4 sm:px-6 lg:px-10';
    const composerPadX = inPanel ? 'px-3 sm:px-7' : 'px-3 sm:px-6 lg:px-10';
    const maxW = inPanel ? 'max-w-2xl' : 'max-w-3xl';
    const composerBusy = isLoading || !!remoteGenDetail;
    return (
      <>
        {/* Thread */}
        <div
          ref={messagesContainerRef}
          onScroll={handleMessagesScroll}
          className={`flex-1 overflow-y-auto overflow-x-hidden overscroll-contain ${isEmpty ? 'min-h-0' : 'pt-5 pb-4'}`}
        >
          <div className={`w-full ${maxW} mx-auto ${padX} min-h-full min-w-0 flex flex-col ${isEmpty ? 'justify-end' : ''}`}>
            <AnimatePresence initial={false}>
              {isEmpty && (
                <motion.div
                  key="hero"
                  className="flex flex-col items-center text-center px-2 pb-5 sm:pb-7"
                  initial={{ opacity: 0, y: 16 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -22, transition: { duration: 0.22, ease: 'easeIn' } }}
                  transition={{ duration: 0.55, ease: [0.16, 1, 0.3, 1] }}
                >
                  <h2 className={`font-display tracking-tight text-foreground leading-tight w-full break-words text-[28px] sm:text-[38px]`}>
                    {modePref === 'work' ? t('ws.work.greeting') : greeting}
                  </h2>
                </motion.div>
              )}
            </AnimatePresence>

            {messages.map((msg, msgIdx) => {
              const isStreamingMsg = isLoading && msg.id === streamingMsgIdRef.current;
              const canRewind = !isLoading && !isDemoMode && !!currentChatId && !remoteGenDetail;
              if (msg.error) {
                return (
                  <motion.div
                    key={msg.id}
                    className="mb-7 sm:mb-10 flex items-start gap-3 rounded-2xl border border-destructive/25 bg-destructive/[0.06] px-4 py-3"
                    initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}
                  >
                    <span className="mt-[7px] w-1.5 h-1.5 rounded-full bg-destructive shrink-0" aria-hidden="true" />
                    <div className="flex-1 min-w-0">
                      {msg.work && <WorkTrace work={msg.work} live={false} onOpenComputer={() => setWorkPanelOpen(true)} />}
                      <p className="font-body text-[14px] text-foreground/85 leading-relaxed">{msg.content}</p>
                      {msg.retryOf && (
                        <button
                          onClick={() => {
                            if (msg.work) {
                              setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, error: false, retryOf: undefined } : m));
                              const promptText = (language === 'es' || !language || String(language).startsWith('es'))
                                ? 'Continúa con el trabajo desde el punto guardado.'
                                : 'Continue the work from the saved checkpoint.';
                              setTimeout(() => handleSend(promptText), 0);
                              return;
                            }
                            const again = msg.retryOf!;
                            // rewind v1: the failed turn may already be stored; replace it instead of repeating it
                            const idx = messages.findIndex(m => m.id === msg.id);
                            let userIdx = idx - 1;
                            while (userIdx >= 0 && !(messages[userIdx].role === 'user' && messages[userIdx].content === again)) userIdx--;
                            const cut = userIdx >= 0 ? userIdx : idx;
                            setTimeout(() => handleSend(again, msg.retryFiles || [],
                              currentChatId ? { rewind: { edit_after: keepIdBefore(messages, cut) }, truncateAt: cut } : { truncateAt: cut }), 0);
                          }}
                          className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-card border border-border/40 hover:border-primary/40 font-body text-[12.5px] text-foreground/85 transition-colors focus-ring"
                        >
                          {msg.work ? t('ws.work.continue') : t('ws.retry')}
                        </button>
                      )}
                    </div>
                  </motion.div>
                );
              }
              if (isStreamingMsg && msg.content === '' && !msg.artifact && msg.work) {
                return (
                  <div key={msg.id}>
                    <WorkTrace work={msg.work} live thinking={streamingThinkingSteps[streamingThinkingSteps.length - 1]}
                      onOpenComputer={workSide ? undefined : () => setWorkPanelOpen(true)} />
                  </div>
                );
              }
              if (isStreamingMsg && msg.content === '' && !msg.artifact && msg.imagePending) {
                return (
                  <ChatMessage key={msg.id} role="ai" content="" isStreaming
                    imagePending={{ ...msg.imagePending, label: streamingThinkingSteps[streamingThinkingSteps.length - 1] }} />
                );
              }
              if (isStreamingMsg && msg.content === '' && !msg.artifact) {
                return (
                  <div key={msg.id}>
                    <DeizaLoader language={language} model={model} thinkingSteps={streamingThinkingSteps} />
                  </div>
                );
              }
              return (
                <Fragment key={msg.id}>
                {msg.role === 'assistant' && msg.work && (
                  <WorkTrace work={msg.work} live={isStreamingMsg}
                    thinking={isStreamingMsg ? streamingThinkingSteps[streamingThinkingSteps.length - 1] : undefined}
                    onOpenComputer={workMode && !workSide ? () => setWorkPanelOpen(true) : undefined} />
                )}
                <ChatMessage
                  key={msg.id}
                  messageId={msg.id}
                  role={msg.role === 'assistant' ? 'ai' : msg.role}
                  content={msg.content}
                  artifact={msg.artifact}
                  isStreaming={isStreamingMsg}
                  attachedFiles={msg.attachedFiles}
                  images={msg.images}
                  onArtifactClick={msg.artifact ? () => handleArtifactClick(msg.artifact!) : undefined}
                  sources={msg.sources}
                  handoff={msg.handoff}
                  onShare={msg.role === 'assistant' && !isDemoMode ? () => handleShareMessage(msg.id) : undefined}
                  canListen={!isDemoMode}
                  canReply={msgIdx === messages.length - 1 && !isLoading}
                  onQuickReply={handleQuickReply}
                  onEdit={canRewind && msg.role === 'user' && !msg.steer ? handleEditMessage : undefined}
                  onRegenerate={canRewind && msg.role === 'assistant' && msgIdx === messages.length - 1 && isServerMessageId(msg.id)
                    && !msg.work && messages.some(m => m.role === 'user') ? handleRegenerate : undefined}
                  stopped={msg.stopped}
                  animateIn={!msg.fromHistory}
                  imagePending={isStreamingMsg && msg.imagePending
                    ? { ...msg.imagePending, label: streamingThinkingSteps[streamingThinkingSteps.length - 1] } : undefined}
                />
                </Fragment>
              );
            })}

            {modePref === 'chat' && !isLoading && !isDemoMode && (() => {
              const last = messages[messages.length - 1];
              const lastUser = [...messages].reverse().find(m => m.role === 'user');
              if (!last || last.role !== 'assistant' || last.error || !lastUser) return null;
              if (!WORK_HINT_DELIVERABLE.test(lastUser.content) || !WORK_HINT_RESEARCH.test(lastUser.content)) return null;
              return (
                <div className="-mt-3 mb-8 flex flex-wrap items-center gap-x-3 gap-y-2 font-body text-[12.5px] text-muted-foreground">
                  <span>{t('ws.work.hint')}</span>
                  <button
                    onClick={() => { const text = lastUser.content; changeMode('work'); setRestoredInput(text); }}
                    className="px-2.5 py-1 rounded-full border border-border/50 text-foreground/80 hover:border-primary/50 hover:text-foreground transition-colors focus-ring"
                  >
                    {t('ws.work.hint_action')}
                  </button>
                </div>
              );
            })()}

            {remoteGenDetail && !isLoading ? (
              <div className="my-2">
                {remoteGenDetail.image ? (
                  /* image forge v1: back on a chat whose image is still being made */
                  <ChatMessage role="ai" content="" isStreaming
                    imagePending={{ ...remoteGenDetail.image, label: remoteGenDetail.thinking }} />
                ) : (
                  <>
                    {remoteGenDetail.work && remoteGenDetail.work.length > 0 && (
                      <div className="mb-3">
                        <WorkTrace
                          work={workFromMeta(remoteGenDetail.work, false)}
                          live
                          thinking={remoteGenDetail.thinking}
                          onOpenComputer={workSide ? undefined : () => setWorkPanelOpen(true)}
                        />
                      </div>
                    )}
                    {remoteGenDetail.content ? (
                      <>
                        {remoteGenDetail.thinking && !remoteGenDetail.work?.length && (
                          <div className="flex items-center gap-2 px-1 pb-2 text-xs font-body text-foreground/60">
                            <Loader2 className="w-3.5 h-3.5 animate-spin text-primary" />
                            {remoteGenDetail.thinking}
                            <span className="text-border/40">·</span>
                            <span className="text-muted-foreground/50">{t('ws.remote.working')}</span>
                          </div>
                        )}
                        <ChatMessage role="ai" content={remoteGenDetail.content} isStreaming artifact={remoteGenDetail.artifact} />
                      </>
                    ) : !remoteGenDetail.work?.length ? (
                      <DeizaLoader language={language} model={model} thinkingSteps={remoteGenDetail.thinking ? [remoteGenDetail.thinking] : []} />
                    ) : null}
                  </>
                )}
              </div>
            ) : null}
            <div ref={messagesEndRef} aria-hidden="true" className="h-px" />
          </div>
        </div>

        {/* Demo mode bar — slim, aligned with input width, non-intrusive */}
        {isDemoMode && (
          <div className={`shrink-0 ${composerPadX} pt-1.5 pb-0`}>
            <div className={`w-full ${maxW} mx-auto flex items-center gap-2 px-1`}>
              <span className="relative flex h-1.5 w-1.5 shrink-0" aria-hidden="true">
                <motion.span
                  className="absolute inline-flex h-full w-full rounded-full bg-primary/40"
                  animate={{ scale: [1, 2.2, 1], opacity: [0.5, 0, 0.5] }}
                  transition={{ duration: 2.2, repeat: Infinity, ease: 'easeOut' }}
                />
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-primary/70" />
              </span>
              <span className="flex-1 font-body text-[10px] text-muted-foreground/60 min-w-0 truncate">
                {t('ws.demo.nosaved')}
              </span>
              <button
                onClick={() => navigate('/login')}
                className="shrink-0 font-body text-[10px] text-primary hover:text-primary/70 font-medium transition-colors focus-ring rounded"
                aria-label={t('ws.createtaccount.free')}
              >
                {t('ws.createtaccount')}
              </button>
            </div>
          </div>
        )}

        {/* Composer — glides from the centre to the dock on the first message */}
        <motion.div
          layout={dockAnim ? 'position' : false}
          transition={{ type: 'spring', stiffness: 250, damping: 32, mass: 0.9 }}
          className={`relative z-10 shrink-0 ${composerPadX} pt-1.5 ${isEmpty ? 'pb-2' : 'pb-safe'}`}
        >
          {/* Soft fade so messages dissolve under the composer instead of clipping */}
          {!isEmpty && (
            <div className="pointer-events-none absolute inset-x-0 -top-8 h-8 bg-gradient-to-t from-background/90 to-transparent" aria-hidden="true" />
          )}
          <AnimatePresence>
            {showScrollDown && !isEmpty && (
              <div className="absolute inset-x-0 bottom-full mb-3 flex justify-center pointer-events-none z-20">
                <motion.button
                  type="button"
                  onClick={() => { haptic('light'); scrollToBottom('smooth'); }}
                  className="pointer-events-auto w-9 h-9 rounded-full bg-card/95 backdrop-blur-md border border-border/50 deiza-shadow-lg flex items-center justify-center text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors focus-ring"
                  initial={{ opacity: 0, y: 10, scale: 0.85 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: 10, scale: 0.85 }}
                  transition={{ type: 'spring', stiffness: 420, damping: 30 }}
                  aria-label={t('ws.scrolldown')}
                  title={t('ws.scrolldown')}
                >
                  <ArrowDown className="w-4 h-4" />
                </motion.button>
              </div>
            )}
          </AnimatePresence>
          {messageQueue.items.some(v => v.chatId === (currentChatId ?? null)) && (
            <div className="w-full max-w-3xl mx-auto mb-2 px-3 py-2 rounded-xl border border-border/40 bg-card/60" aria-label={t('queue.title')}>
              <div className="flex justify-between items-center gap-2 text-xs text-muted-foreground mb-1">
                <span>{t('queue.title')} · {messageQueue.items.filter(v => v.chatId === (currentChatId ?? null)).length}</span>
                <button type="button" className="text-primary p-1 focus-ring rounded" onClick={() => messageQueue.setPaused(!messageQueue.paused)}>
                  {t(messageQueue.paused ? 'queue.resume' : 'queue.pause')}
                </button>
              </div>
              <div className="max-h-36 overflow-y-auto">
                {messageQueue.items.filter(v => v.chatId === (currentChatId ?? null)).map(item => (
                  <div key={item.id} className="flex items-center gap-2 py-1.5 text-xs border-t border-border/20">
                    <span className="flex-1 min-w-0 line-clamp-2">{item.text || item.files.map(f => f.name).join(', ')}{item.text && item.files.length ? ` · ${item.files.length} ${t('ci.attach')}` : ''}</span>
                    <button type="button" className="text-primary shrink-0 p-1 rounded focus-ring" onClick={() => void sendQueuedNow(item)}>{t('ci.send_now')}</button>
                    {!item.files.length && <button type="button" title={t('queue.edit')} aria-label={t('queue.edit')} className="p-1 rounded focus-ring" onClick={() => { setRestoredInput(item.text); messageQueue.remove(item.id); }}><Pencil className="w-3.5 h-3.5" /></button>}
                    <button type="button" title={t('queue.remove')} aria-label={t('queue.remove')} className="p-1 rounded focus-ring" onClick={() => messageQueue.remove(item.id)}><X className="w-3.5 h-3.5" /></button>
                  </div>
                ))}
              </div>
              <p className="text-[10px] text-muted-foreground/70 pt-1">{t(!messageQueue.stored ? 'queue.unsaved' : messageQueue.paused ? 'queue.restored' : 'queue.scope')}</p>
            </div>
          )}
          <ChatInput
            onSend={handleSend}
            onStop={handleStop}
            model={model}
            onModelChange={setModel}
            disabled={showNameDialog}
            busy={composerBusy}
            chatId={currentChatId}
            onQueue={!isDemoMode ? enqueueMessage : undefined}
            onSteer={composerBusy && !isDemoMode ? immediateMessage : undefined}
            onOpenCode={!isDemoMode ? openCode : undefined}
            onOpenBrowser={!isDemoMode ? () => {
              const text = language === 'es' ? 'Abre el navegador' : 'Open the browser';
              if (composerBusy) void immediateMessage(text);
              else handleSend(text, [], { mode: 'work' });
            } : undefined}
            restoredValue={restoredInput}
            isDemo={isDemoMode}
            userPlan={userPlan}
            onUpgradeClick={() => navigate('/plans')}
            variant={isEmpty ? 'hero' : 'dock'}
            placeholder={modePref === 'work' ? t('ws.work.placeholder') : undefined}  // work polish v1
            effort={effort}
            onEffortChange={setEffort}
            mode={modePref}
            onModeChange={isAuthenticated && !isDemoMode ? changeMode : undefined}
            leftSlot={isEmpty && isAuthenticated && !isDemoMode && !currentChatId
              ? <ProjectMenu projects={projects} activeId={activeProjectId} onChange={setActiveProjectId} />
              : undefined}
            workPanel={workMode && currentChatId && !isDemoMode ? {
              open: workPanelOpen,
              label: t('ws.work.toggle'),
              onToggle: () => {
                if (workPanelOpen) { workPanelDismissedRef.current = true; setWorkPanelOpen(false); setWorkMax(false); }
                else { workPanelDismissedRef.current = false; setWorkPanelOpen(true); }
              },
            } : undefined}
          />
        </motion.div>

        {/* Empty state: rotating suggestion + spacer that keeps the composer near the centre */}
        {isEmpty && (
          <div className={`min-h-0 shrink flex flex-col items-center pt-3 pb-safe overflow-hidden flex-[1.15_1_0%]`}>
            <SamplePromptCarousel lang={language} onPick={(p) => setRestoredInput(p)} work={modePref === 'work'} />
            {isAuthenticated && !isTouchDevice && (
              <div className="hidden md:flex items-center gap-5 mt-7 font-body text-[11px] text-muted-foreground/40 select-none">
                {[
                  [`${modKey}K`, t('ws.kbd.new')],
                  [`${modKey}B`, t('ws.kbd.sidebar')],
                  ['/', t('ws.kbd.focus')],
                  ['Esc', t('ws.kbd.stop')],
                ].map(([k, label]) => (
                  <span key={k} className="flex items-center gap-1.5">
                    <kbd className="px-1.5 py-0.5 rounded-md border border-border/40 bg-muted/30 text-[10px] font-medium text-muted-foreground/60 tracking-wide">{k}</kbd>
                    <span>{label}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}
      </>
    );
  };

  return (
    <div className="h-[100dvh] w-full flex bg-background relative overflow-hidden">
      <AmbientRose />
      <NameSetupDialog open={showNameDialog} onClose={handleNameDialogClose} />
      <TrialOffer userId={user?.id} plan={userPlan} trialAvailable={trialAvailable} suppressed={showNameDialog || gas55Open || announceOpen} />
      <Gas55Modal
        open={gas55Open && !showNameDialog}
        live={gasLive55}
        onClose={closeGas55}
        onTry={() => { closeGas55(); setModel('gas'); }}
        onReadMore={() => { closeGas55(); navigate('/noticias?post=gas55'); }}
      />
      <Liquid55Modal
        open={liquid55Open && !gas55Open && !showNameDialog}
        onClose={closeLiquid55}
        onTry={() => {
          closeLiquid55();
          setModel('liquid');
        }}
        onReadMore={() => { closeLiquid55(); navigate('/noticias?post=liquid55'); }}
      />
      <Solid55Modal
        open={solid55Open && !gas55Open && !liquid55Open && !showNameDialog}
        paid={!['free', 'prueba'].includes(userPlan)}
        onClose={closeSolid55}
        onTry={() => {
          closeSolid55();
          if (!['free', 'prueba'].includes(userPlan)) setModel('solid'); else navigate('/plans');
        }}
        onReadMore={() => { closeSolid55(); navigate('/noticias?post=solid55'); }}
      />
      <AnnouncementModal
        open={announceOpen && !gas55Open && !liquid55Open && !solid55Open && !showNameDialog}
        onClose={closeAnnouncement}
        onTry={() => { closeAnnouncement(); navigate('/desktop'); }}
        onReadMore={() => { closeAnnouncement(); navigate('/noticias?post=deiza-escritorio'); }}
      />

      {/* Floating Announcement Toast for Deiza Code */}
      <AnimatePresence>
        {codeBannerOpen && !gas55ShownRef.current && !gas55Open && !announceOpen && !liquid55Open && !solid55Open && !showNameDialog && !inDesktopApp && (
          <motion.div
            initial={{ opacity: 0, y: 20, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 15, scale: 0.95 }}
            transition={{ duration: 0.3, ease: 'easeOut' }}
            className="fixed bottom-5 right-5 z-50 max-w-sm w-[calc(100vw-2.5rem)] sm:w-96 rounded-2xl border border-border/50 bg-card/95 p-4 deiza-shadow-lg text-foreground"
          >
            <div className="flex items-start gap-3.5">
              <CapuSprite cycle={['hello', 'typing', 'coffee', 'bloom']} px={1.75} className="shrink-0 -ml-1 -mt-1" label="Capu, la mascota de Deiza Code" />
              <div className="min-w-0 flex-1">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="text-[10px] font-body font-semibold uppercase tracking-[0.16em] text-primary/80">Deiza Code</span>
                    <h4 className="font-display text-[17px] leading-tight text-foreground mt-0.5">Conoce a Capu</h4>
                  </div>
                  <button
                    onClick={closeCodeBanner}
                    className="text-muted-foreground/60 hover:text-foreground transition-colors p-1 -mr-1 rounded-lg hover:bg-white/5"
                    aria-label="Cerrar"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
                <p className="font-body text-xs text-muted-foreground mt-1.5 leading-relaxed">
                  La mascota de Deiza Code programa contigo y florece al terminar. Y si se acaba tu uso a mitad de una tarea, Deiza ya no corta: la cierra y te deja el traspaso.
                </p>
              </div>
            </div>

            <div className="mt-3.5 flex items-center gap-2">
              <button
                onClick={() => { closeCodeBanner(); navigate('/code'); }}
                className="flex-1 px-3 py-1.5 rounded-xl bg-primary hover:brightness-110 text-primary-foreground font-body text-xs font-medium transition text-center shadow-sm"
              >
                Ver Deiza Code
              </button>
              <button
                onClick={() => { closeCodeBanner(); navigate('/noticias?post=capu'); }}
                className="px-3 py-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-muted-foreground hover:text-foreground font-body text-xs transition"
              >
                Leer la noticia
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Project detail panel */}
      <ProjectPanel
        projectId={projectPanelId}
        open={projectPanelId !== null}
        onClose={() => setProjectPanelId(null)}
        onNewChat={startProjectChat}
        onOpenChat={(cid) => handleChatSelect(cid)}
        onDeleted={() => { loadProjects(); loadChats(); setActiveProjectId(null); }}
        language={language}
      />

      {/* In-app delete confirmation (replaces native window.confirm) */}
      <ConfirmDialog
        open={confirmDeleteChatId !== null}
        title={t('ws.confirm.delete.title')}
        message={(() => {
          const chatTitle = chats.find(c => c.id === confirmDeleteChatId)?.title;
          return t('ws.confirm.delete.message', { title: chatTitle || t('ws.err.thisconversation') });
        })()}
        confirmLabel={t('ws.delete')}
        cancelLabel={t('ws.cancel')}
        destructive
        onCancel={() => setConfirmDeleteChatId(null)}
        onConfirm={() => { if (confirmDeleteChatId !== null) performDeleteChat(confirmDeleteChatId); setConfirmDeleteChatId(null); }}
      />

      {/* Mobile: long-press a conversation → action sheet (rename / delete) */}
      <ActionSheet
        open={!!sheetChat}
        onClose={() => setSheetChat(null)}
        title={sheetChat?.title}
        cancelLabel={t('ws.cancel')}
        actions={sheetChat ? [
          {
            label: sheetChat.pinned ? t('ws.unpin') : t('ws.pin'),
            icon: sheetChat.pinned ? PinOff : Pin,
            onClick: () => performTogglePin(sheetChat.id),
          },
          {
            label: t('ws.rename'),
            icon: Pencil,
            onClick: () => {
              setEditingChatId(sheetChat.id);
              setEditingTitle(sheetChat.title);
            },
          },
          {
            label: t('ws.deleteconversation'),
            icon: Trash2,
            destructive: true,
            onClick: () => setConfirmDeleteChatId(sheetChat.id),
          },
        ] : []}
      />

      {/* ── Mobile sidebar — always in DOM, position driven by motion value ── */}
      {isAuthenticated && isMobile && (
        <>
          {/* Backdrop: opacity + pointer-events driven by sidebar x position */}
          <motion.div
            className="fixed inset-0 z-40 bg-black/40"
            style={{ opacity: mobileSidebarOpacity, pointerEvents: mobileSidebarPointerEvents as any }}
            onClick={() => { haptic('light'); setSidebarOpen(false); }}
            aria-hidden="true"
          />
          {/* Sidebar panel */}
          <motion.aside
            className="fixed inset-y-0 left-0 z-50 flex flex-col shrink-0 bg-card/97 backdrop-blur-xl deiza-border border-t-0 border-b-0 border-l-0 overflow-hidden shadow-2xl"
            style={{ x: mobileSidebarX, width: MOBILE_SIDEBAR_W }}
            aria-label="Conversation history"
          >
          <SidebarContent
            isMobile={isMobile}
            user={user}
            userPlan={userPlan}
            planUsage={planUsage}
            resetLabel={sidebarResetLabel}
            chats={chats}
            currentChatId={currentChatId}
            processingChatIds={processingChatIds}
            isChatUnread={isChatUnread}
            editingChatId={editingChatId}
            editingTitle={editingTitle}
            setEditingTitle={setEditingTitle}
            onSelectChat={handleChatSelect}
            onStartEdit={startEditTitle}
            onSaveEdit={saveEditTitle}
            onCancelEdit={() => setEditingChatId(null)}
            onTogglePin={toggleChatPin}
            onDeleteChat={handleDeleteChat}
            longPressHandlers={chatLongPressHandlers}
            onNewChat={handleNewChat}
            projects={projects}
            creatingProject={creatingProject}
            newProjectName={newProjectName}
            setNewProjectName={setNewProjectName}
            onSubmitProject={handleCreateProject}
            onStartCreateProject={() => { setCreatingProject(true); setNewProjectName(''); }}
            onCancelCreateProject={() => { setCreatingProject(false); setNewProjectName(''); }}
            onOpenProject={(id) => setProjectPanelId(id)}
            onLogout={handleLogout}
  modKey={isTouchDevice ? '' : modKey}
          />
          </motion.aside>
        </>
      )}

      {/* ── Desktop sidebar (collapsible, authenticated only) ── */}
      <AnimatePresence initial={false}>
        {isAuthenticated && sidebarOpen && !isMobile && (
          <motion.aside
            key="sidebar-desktop"
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: 276, opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            transition={{ duration: 0.22, ease: 'easeInOut' }}
            className="relative z-20 flex flex-col shrink-0 bg-card/80 backdrop-blur-sm deiza-border border-t-0 border-b-0 border-l-0 overflow-hidden"
            aria-label="Conversation history"
          >
            <SidebarContent
              isMobile={isMobile}
              user={user}
              userPlan={userPlan}
              planUsage={planUsage}
              resetLabel={sidebarResetLabel}
              chats={chats}
              currentChatId={currentChatId}
              processingChatIds={processingChatIds}
              isChatUnread={isChatUnread}
              editingChatId={editingChatId}
              editingTitle={editingTitle}
              setEditingTitle={setEditingTitle}
              onSelectChat={handleChatSelect}
              onStartEdit={startEditTitle}
              onSaveEdit={saveEditTitle}
              onCancelEdit={() => setEditingChatId(null)}
              onTogglePin={toggleChatPin}
              onDeleteChat={handleDeleteChat}
              longPressHandlers={chatLongPressHandlers}
              onNewChat={handleNewChat}
              projects={projects}
              creatingProject={creatingProject}
              newProjectName={newProjectName}
              setNewProjectName={setNewProjectName}
              onSubmitProject={handleCreateProject}
              onStartCreateProject={() => { setCreatingProject(true); setNewProjectName(''); }}
              onCancelCreateProject={() => { setCreatingProject(false); setNewProjectName(''); }}
              onOpenProject={(id) => setProjectPanelId(id)}
              onLogout={handleLogout}
  modKey={isTouchDevice ? '' : modKey}
            />
          </motion.aside>
        )}
      </AnimatePresence>

      {/* ── Main column ── */}
      <div className="flex-1 flex flex-col min-w-0 relative overflow-x-hidden">

        {/* Messages + Input — resizable panels on desktop, overlay on mobile */}
        <div className="flex-1 flex overflow-x-hidden min-h-0">
          {/* One stable tree: the chat panel is never remounted when the artifact panel
              opens or closes (that remount reloaded every image and iframe in the thread). */}
          <PanelGroup direction="horizontal" className="flex-1">
            <Panel id="chat" order={1} defaultSize={sidePanel ? 52 : 100} minSize={30}>
              <div className="flex flex-col h-full min-h-0 min-w-0 relative overflow-x-hidden">
              <header className="relative shrink-0 flex items-center justify-between px-3 sm:px-6 h-[calc(56px+env(safe-area-inset-top,0px))] pt-[env(safe-area-inset-top,0px)] border-b border-border/25 bg-background/70 backdrop-blur-md">
                <div className="flex items-center gap-1.5 sm:gap-2 min-w-0">
                  {isAuthenticated && (
                    <button onClick={() => { haptic('light'); setSidebarOpen(v => !v); }} className="p-2 hover:bg-muted rounded-full transition-colors focus-ring shrink-0" aria-label={sidebarOpen ? t('ws.close.sidebar') : t('ws.open.sidebar')}>
                      {sidebarOpen ? <PanelLeftClose className="w-4 h-4 text-muted-foreground" /> : <PanelLeftOpen className="w-4 h-4 text-muted-foreground" />}
                    </button>
                  )}
                  <button onClick={handleLogoClick} className="flex items-center gap-2 hover:opacity-70 transition-opacity focus-ring rounded-lg shrink-0" aria-label={isDemoMode ? t('ws.home') : t('ws.newchat')}>
                    <img src={logo} alt="" className="w-10 h-10 sm:w-12 sm:h-12 blend-multiply" aria-hidden="true" />
                    <span className="font-display text-[22px] sm:text-[26px] tracking-tight text-foreground">Deiza</span>
                  </button>
                  {/* Active project chip */}
                  {activeProjectId && !sidePanel && (() => {
                    const p = projects.find(x => x.id === activeProjectId);
                    return p ? (
                      <button
                        onClick={() => setProjectPanelId(p.id)}
                        className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-primary/10 hover:bg-primary/20 transition-colors focus-ring max-w-[130px] sm:max-w-[200px]"
                        title={p.name}
                      >
                        <FolderOpen className="w-3 h-3 text-primary shrink-0" />
                        <span className="font-body text-[11px] text-primary truncate">{p.name}</span>
                      </button>
                    ) : null;
                  })()}
                </div>
                <div className="flex items-center gap-0.5 sm:gap-1 shrink-0">
                  {isAuthenticated && !['signet', 'ultra', 'team', 'company'].includes(userPlan) && !native && !sidePanel && (
                    <motion.button
                      onClick={() => navigate('/plans')}
                      className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-full bg-muted/50 hover:bg-muted transition-colors focus-ring"
                      initial={{ opacity: 0, scale: 0.9 }}
                      animate={{ opacity: 1, scale: 1 }}
                      transition={{ delay: 0.6 }}
                      aria-label={t('ws.plan.viewplans')}
                    >
                      <Sparkles className="w-3 h-3 text-violet-400" />
                      <span className="font-body text-[11px] text-muted-foreground hidden sm:inline">
                        {userPlan === 'free' ? t('ws.upgrade') : t('ws.gosignet')}
                      </span>
                    </motion.button>
                  )}
                  {isAuthenticated && planUsage && planUsage.token_limit > 0 && !sidePanel && (() => {
                    const pct = planUsage.tokens_used / planUsage.token_limit;
                    if (pct < 0.7) return null;
                    return (
                      <motion.button
                        onClick={() => navigate('/plans')}
                        className="flex items-center gap-1 px-2 py-1.5 rounded-full bg-amber-500/10 hover:bg-amber-500/20 transition-colors focus-ring"
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        aria-label={t('ws.usage.nearlimit')}
                      >
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0" />
                        <span className="font-body text-[11px] text-amber-400 hidden sm:inline">
                          {planUsage.state === 'grace' ? t('ws.usage.grace') : `${Math.min(100, Math.round(pct * 100))}%`}
                        </span>
                      </motion.button>
                    );
                  })()}
                  {!isDemoMode && isAuthenticated && currentChatId && messages.length > 0 && (
                    <button onClick={handleShareChat} className="hidden sm:inline-flex p-2 hover:bg-muted rounded-full transition-colors focus-ring" aria-label={t('ws.share.chat')} title={t('ws.share.chat')}>
                      <Share2 className="w-4 h-4 text-muted-foreground" />
                    </button>
                  )}
                  {isAuthenticated && !isDemoMode && (
                    <button onClick={() => navigate('/search')} className="p-2 hover:bg-muted rounded-full transition-colors focus-ring" aria-label="Deiza Search" title="Deiza Search">
                      <Search className="w-4 h-4 text-muted-foreground" />
                    </button>
                  )}
                  {isAuthenticated && !isDemoMode && showDesktopDownload && (
                    <button onClick={() => navigate('/desktop')} className="hidden sm:inline-flex p-2 hover:bg-muted rounded-full transition-colors focus-ring" aria-label={t('ws.desktop')} title={t('ws.desktop')}>
                      <MonitorDown className="w-4 h-4 text-muted-foreground" />
                    </button>
                  )}
                  {isAuthenticated && !isDemoMode && (
                    <button onClick={openCode} className="p-2 hover:bg-muted rounded-full transition-colors focus-ring" aria-label="Deiza Code" title="Deiza Code">
                      <Code2 className="w-4 h-4 text-muted-foreground" />
                    </button>
                  )}
                  {isAuthenticated && !isDemoMode && !sidePanel && (
                    <button onClick={() => navigate('/docs')} className="hidden sm:inline-flex p-2 hover:bg-muted rounded-full transition-colors focus-ring" aria-label={t('ws.docs')} title={t('ws.docs')}>
                      <BookOpen className="w-4 h-4 text-muted-foreground" />
                    </button>
                  )}
                </div>
              </header>

              {renderThread(sidePanel)}

              {(isMobile || workMax) && workMode && workPanelOpen && !!currentChatId && (
                <WorkPanel overlay chatId={currentChatId} shot={workShot} onShot={setWorkShot} files={workFiles}
                  agentBusy={isLoading || !!remoteGenDetail} maximized={workMax} onToggleMax={isMobile ? undefined : () => setWorkMax(v => !v)}
                  model={model} effort={effort} userPlan={userPlan} onModelChange={setModel} onEffortChange={setEffort}
                  onSend={text => handleSteer(text, currentChatId, { model, effort, mode: 'work' })} onStop={handleStop}
                  work={remoteGenDetail?.work ? workFromMeta(remoteGenDetail.work, false) : messages.filter(m => m.work).slice(-1)[0]?.work}
                  onClose={() => { workPanelDismissedRef.current = true; setWorkPanelOpen(false); setWorkMax(false); }} />
              )}
              {/* Mobile artifact overlay — bottom sheet */}
              {isMobile && (
                <ArtifactPanel
                  open={artifactOpen}
                  onClose={() => setArtifactOpen(false)}
                  artifact={activeArtifact}
                  historyIndex={artifactHistoryIndex}
                  historyTotal={artifactHistory.length}
                  onPrev={handleArtifactPrev}
                  onNext={handleArtifactNext}
                />
              )}
              </div>
            </Panel>

            {sidePanel && (
              <>
                <PanelResizeHandle id="artifact-handle" className="w-1.5 group flex items-center justify-center bg-transparent hover:bg-border/40 transition-colors cursor-col-resize relative">
                  <div className="w-0.5 h-12 rounded-full bg-border/40 group-hover:bg-border group-active:bg-primary/40 transition-colors" />
                </PanelResizeHandle>
                <Panel id="artifact" order={2} defaultSize={48} minSize={25}>
                  {artifactOpen ? (
                  <ArtifactPanel
                    open={artifactOpen}
                    onClose={() => setArtifactOpen(false)}
                    artifact={activeArtifact}
                    inline
                    historyIndex={artifactHistoryIndex}
                    historyTotal={artifactHistory.length}
                    onPrev={handleArtifactPrev}
                    onNext={handleArtifactNext}
                  />
                  ) : (
                  <WorkPanel
                    chatId={currentChatId}
                    shot={workShot}
                    onShot={setWorkShot}
                    files={workFiles}
                    agentBusy={isLoading || !!remoteGenDetail}
                    model={model} effort={effort} userPlan={userPlan} onModelChange={setModel} onEffortChange={setEffort}
                    onSend={text => handleSteer(text, currentChatId, { model, effort, mode: 'work' })} onStop={handleStop}
                    work={remoteGenDetail?.work ? workFromMeta(remoteGenDetail.work, false) : messages.filter(m => m.work).slice(-1)[0]?.work}
                    maximized={false}
                    onToggleMax={() => setWorkMax(true)}
                    onClose={() => { workPanelDismissedRef.current = true; setWorkPanelOpen(false); }}
                  />
                  )}
                </Panel>
              </>
            )}
          </PanelGroup>
        </div>
      </div>
    </div>
  );
};

export default Workspace;
