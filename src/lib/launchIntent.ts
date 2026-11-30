/** Only direct launch commands become client actions; questions and quoted examples stay chat. */
export function launchIntent(text: string): 'code' | 'browser' | null {
  const normalized = text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  const command = normalized.replace(/^(?:por favor[, ]+|please[, ]+|(?:puedes|podrias)\s+|(?:quiero|necesito) que\s+)*/, '');
  if (/^(?:abre(?:me)?|abrir|inicia|arranca|lanza|instancia|open|start|launch)\s+(?:una?\s+(?:nueva?\s+)?(?:sesion|instancia)\s+de\s+)?(?:el\s+|deiza\s+)?code\b/.test(command)) return 'code';
  if (/^(?:abre(?:me)?|abrir|inicia|arranca|lanza|instancia|open|start|launch)\s+(?:el\s+|un\s+|the\s+)?(?:navegador|browser)\b/.test(command)) return 'browser';
  return null;
}
