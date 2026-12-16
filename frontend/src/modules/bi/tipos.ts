/** Tipos del tablero, tomados del OpenAPI de /api/bi (src/api/schema.d.ts). */
import type { components, paths } from '@/api/schema'

type S = components['schemas']

export type Kpi = S['Kpi']
export type Meta = S['Meta']
export type RespuestaFiltros = S['RespuestaFiltros']
export type RespuestaPulso = S['RespuestaPulso']
export type RespuestaCuellos = S['RespuestaCuellos']
export type RespuestaPlata = S['RespuestaPlata']
export type RespuestaLogistica = S['RespuestaLogistica']
export type RespuestaDiagnostico = S['RespuestaDiagnostico']
export type RespuestaEstudiosPositividad = S['RespuestaEstudiosPositividad']
export type FilaEstudioPositividad = S['FilaEstudioPositividad']

export type FilaDiasEstado = S['FilaDiasEstado']
export type FilaEstancado = S['FilaEstancado']

type Query<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer Q } } } ? NonNullable<Q> : never

export type QueryPulso = Query<'/api/bi/pulso'>
export type QueryCuellos = Query<'/api/bi/cuellos'>
export type QueryPlata = Query<'/api/bi/plata'>
export type QueryLogistica = Query<'/api/bi/logistica'>
export type QueryDiagnostico = Query<'/api/bi/diagnostico'>
export type QueryEstudiosPositividad = Query<'/api/bi/diagnostico/estudios'>

/** Filtros comunes a todas las páginas (viven en la query string). */
export interface FiltrosComunes {
  anio?: number[]
  mes?: number[]
  grupo?: string[]
  patologia_key?: number[]
  obra_social_key?: number[]
}
