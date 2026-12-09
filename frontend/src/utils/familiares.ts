import type { Esquemas } from '@/api/cliente'

type Familiar = Esquemas['FamiliarEntrada']
type Parentesco = Esquemas['Parentesco']

/** La API de familiograma distingue lado materno y paterno sólo para estos parentescos. */
const CON_LADO = new Set<Parentesco>(['ABUELO', 'ABUELA', 'TIO', 'TIA', 'PRIMO', 'PRIMA'])
export const requiereLado = (p: Parentesco): boolean => CON_LADO.has(p)

/** Mensaje si alguna fila está incompleta (nombre, apellido o lado); null si se puede enviar. */
export function errorFamiliares(lista: Familiar[]): string | null {
  const incompleto = lista.some(
    (f) => !f.nombre.trim() || !f.apellido.trim() || (requiereLado(f.parentesco) && !f.lado),
  )
  return incompleto
    ? 'Completá nombre y apellido de cada familiar (y el lado si es abuelo, tío o primo), o quitá la fila vacía.'
    : null
}
