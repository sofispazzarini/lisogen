/** Paleta del tablero, sobre las variables de tema (src/styles/bi.css → base.css de LisoGen).
 *  El rojo de alerta se reserva para estancados, deuda de más de 90 días y el KPI deuda_90 > 0. */

export const INTERNO = 'var(--chart-1)' // Laboratorio, Logística, Bioinformática
export const EXTERNO = 'var(--chart-2)' // Paciente, Obra Social, Corea y FedEx
export const ALERTA = 'var(--chart-alerta)'

/** El mismo color, más claro (mezclado con el fondo de la tarjeta: sirve en claro y en oscuro). */
export function claro(color: string, porcentaje = 45): string {
  return `color-mix(in srgb, ${color} ${porcentaje}%, var(--card))`
}

export function porResponsable(esExterno: boolean): string {
  return esExterno ? EXTERNO : INTERNO
}

/** Categorías sin significado de alerta (tipos de caja, etapas, …). */
export const CATEGORIAS = ['var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)', 'var(--chart-5)', claro('var(--chart-2)', 55)]

/** Tramos de deuda por `orden_tramo` (1 = 0–30 días … 4 = más de 90): un mismo color de claro a oscuro, y el
 *  último tramo en alerta. */
export function tramo(orden: number): string {
  const escala: Record<number, string> = {
    1: claro(INTERNO, 30),
    2: claro(INTERNO, 60),
    3: INTERNO,
    4: ALERTA,
  }
  return escala[orden] ?? INTERNO
}

/** Escala para el mapa (Leaflet pinta atributos SVG: necesita colores concretos, no var()). */
export const ESCALA_MAPA = ['#a9d3cf', '#5fb0a9', '#0e6a67', '#073f3d']
