/** Formato es-AR para el tablero. Sólo presenta: los números ya vienen calculados (y redondeados) de la API. */
import type { Kpi } from './tipos'

const LOCALE = 'es-AR'
const entero0 = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 })
const decimal1 = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const decimal2 = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']

export const SIN_DATO = '—'

type N = number | null | undefined

const vacio = (v: N): v is null | undefined => v === null || v === undefined || Number.isNaN(v)

export function entero(v: N): string {
  return vacio(v) ? SIN_DATO : entero0.format(v)
}

export function decimal(v: N): string {
  return vacio(v) ? SIN_DATO : decimal1.format(v)
}

/** "USD 5.899"; con `exacto`, "USD 5.899,00" (tooltips). */
export function usd(v: N, exacto = false): string {
  return vacio(v) ? SIN_DATO : `USD ${(exacto ? decimal2 : entero0).format(v)}`
}

/** "54,2 días" */
export function dias(v: N): string {
  return vacio(v) ? SIN_DATO : `${decimal1.format(v)} días`
}

/** "17,2 %" */
export function pct(v: N): string {
  return vacio(v) ? SIN_DATO : `${decimal1.format(v)} %`
}

/** "2026-12-14" → "14/12/2026" (sin pasar por Date: no hay corrimiento por zona horaria). */
export function fechaCorte(iso: string | null | undefined): string {
  if (!iso) return SIN_DATO
  const [a, m, d] = iso.slice(0, 10).split('-')
  return `${d}/${m}/${a}`
}

/** "2026-03" → "mar 2026"; "2026-T3" → "T3 2026"; "2026" → "2026". */
export function periodo(p: string): string {
  const mes = /^(\d{4})-(\d{2})$/.exec(p)
  if (mes) return `${MESES[Number(mes[2]) - 1]} ${mes[1]}`
  const trim = /^(\d{4})-T(\d)$/.exec(p)
  if (trim) return `T${trim[2]} ${trim[1]}`
  return p
}

/** Versión corta para ejes: "mar 25". */
export function periodoCorto(p: string): string {
  return periodo(p).replace(/ (\d{2})(\d{2})$/, ' $2')
}

/** Valor de un KPI según su unidad. */
export function valorKpi(k: Pick<Kpi, 'valor' | 'unidad'>): string {
  const v = k.valor
  if (v === null || v === undefined) return SIN_DATO
  if (typeof v === 'string') return v
  switch (k.unidad) {
    case 'USD':
      return usd(v)
    case 'días':
      return dias(v)
    case '%':
      return pct(v)
    default:
      return entero(v)
  }
}

/** Unidad que se muestra al lado del valor (las que no quedan ya dentro del texto formateado). */
export function unidadVisible(k: Pick<Kpi, 'valor' | 'unidad'>): string {
  if (typeof k.valor !== 'number') return ''
  return ['USD', 'días', '%'].includes(k.unidad) ? '' : k.unidad
}

/** Para los ejes: sin decimales ("8.000 días", "USD 20.000", "40 %"). */
export function eje(formato: (v: number | null) => string): (v: number | null) => string {
  if (formato === dias) return (v) => (vacio(v) ? '' : `${entero0.format(v)} días`)
  if (formato === pct) return (v) => (vacio(v) ? '' : `${entero0.format(v)} %`)
  return formato
}

/** "Dic 2026 llega hasta el 14/12." si alguna fila es el mes del corte sin terminar (`parcial`, de la API). */
export function notaParcial(
  filas: readonly { parcial?: boolean }[],
  periodoDe: (f: never) => string,
  corte: string | null | undefined,
): string | null {
  const fila = filas.find((f) => f.parcial)
  if (!fila || !corte) return null
  const p = periodo(periodoDe(fila as never))
  const [, mes, dia] = corte.slice(0, 10).split('-')
  return `${p.charAt(0).toUpperCase()}${p.slice(1)} llega hasta el ${dia}/${mes}.`
}

const FECHA_HORA = new Intl.DateTimeFormat('es-AR', {
  timeZone: 'America/Argentina/Buenos_Aires',
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

/** Instante ISO → "14/12/2026 18:19" en hora argentina. */
export function fechaHora(iso: string | null | undefined): string {
  if (!iso) return SIN_DATO
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? SIN_DATO : FECHA_HORA.format(d).replace(',', '')
}

/** Une la lectura de un gráfico con una nota (la del mes parcial). */
export function conNota(lectura: string | null, nota: string | null): string | null {
  return [lectura, nota].filter(Boolean).join(' ') || null
}

/** Corta etiquetas largas para los ejes (el tooltip muestra el texto completo). */
export function corto(texto: string, max = 26): string {
  return texto.length > max ? `${texto.slice(0, max - 1)}…` : texto
}
