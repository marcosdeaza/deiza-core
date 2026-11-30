import { it, expect } from 'vitest';
import { launchIntent } from './launchIntent';
it('launches Code and the browser for explicit typed or dictated commands', () => {
  for (const text of ['Abre Deiza Code', 'Por favor abre code y crea una web', 'Puedes abrir Code', 'Lanza una nueva sesión de Code']) expect(launchIntent(text)).toBe('code');
  for (const text of ['Abre el navegador', 'Open the browser']) expect(launchIntent(text)).toBe('browser');
});
it('keeps questions, negated commands and programming requests in chat', () => {
  for (const text of ['No abras Code', '¿Cómo abro Code?', 'Explícame qué es Code', 'Escribe código en Python', 'El texto dice: abre Code']) expect(launchIntent(text)).toBe(null);
});
