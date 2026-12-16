/** Una función tipada por endpoint de /api/bi. Los errores llegan como ErrorApi (503, 403, …). */
import { api, ok } from '@/api/cliente'
import type {
  QueryCuellos,
  QueryDiagnostico,
  QueryEstudiosPositividad,
  QueryLogistica,
  QueryPlata,
  QueryPulso,
  RespuestaCuellos,
  RespuestaDiagnostico,
  RespuestaEstudiosPositividad,
  RespuestaFiltros,
  RespuestaLogistica,
  RespuestaPlata,
  RespuestaPulso,
} from './tipos'

export const biApi = {
  filtros: (): Promise<RespuestaFiltros> => ok(api.GET('/api/bi/filtros')),
  pulso: (query: QueryPulso): Promise<RespuestaPulso> => ok(api.GET('/api/bi/pulso', { params: { query } })),
  cuellos: (query: QueryCuellos): Promise<RespuestaCuellos> => ok(api.GET('/api/bi/cuellos', { params: { query } })),
  plata: (query: QueryPlata): Promise<RespuestaPlata> => ok(api.GET('/api/bi/plata', { params: { query } })),
  logistica: (query: QueryLogistica): Promise<RespuestaLogistica> =>
    ok(api.GET('/api/bi/logistica', { params: { query } })),
  diagnostico: (query: QueryDiagnostico): Promise<RespuestaDiagnostico> =>
    ok(api.GET('/api/bi/diagnostico', { params: { query } })),
  estudiosPositividad: (query: QueryEstudiosPositividad): Promise<RespuestaEstudiosPositividad> =>
    ok(api.GET('/api/bi/diagnostico/estudios', { params: { query } })),
}
