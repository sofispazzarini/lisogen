/** Filtros y parámetros de drill down en la query string: se comparten con un link y el botón Atrás vuelve un
 *  nivel. Las opciones de los selectores se piden una sola vez por sesión del tablero. */
import { computed, shallowRef } from 'vue'
import { useRoute, useRouter, type LocationQuery } from 'vue-router'
import { biApi } from '../api'
import { dwCaido, tipoError } from './useBi'
import type { FiltrosComunes, RespuestaFiltros } from '../tipos'

export const COMUNES = ['anio', 'mes', 'grupo', 'patologia_key', 'obra_social_key'] as const

const opciones = shallowRef<RespuestaFiltros | null>(null)
let pedido: Promise<void> | null = null

function primero(v: LocationQuery[string]): string | undefined {
  const s = Array.isArray(v) ? v[0] : v
  return s === null || s === undefined || s === '' ? undefined : s
}

/** Sólo los filtros comunes de una query (para los links entre pestañas). */
export function soloComunes(query: LocationQuery): LocationQuery {
  const q: LocationQuery = {}
  for (const k of COMUNES) if (query[k] !== undefined) q[k] = query[k]
  return q
}

export function useFiltros() {
  const route = useRoute()
  const router = useRouter()

  function numero(clave: string): number | undefined {
    const s = primero(route.query[clave])
    const n = s === undefined ? NaN : Number(s)
    return Number.isInteger(n) ? n : undefined
  }

  function texto(clave: string): string | undefined {
    return primero(route.query[clave])
  }

  /** Uno de los valores permitidos o el de por defecto (la API igual valida con 422). */
  function opcion<T extends string>(clave: string, permitidos: readonly T[], porDefecto: T): T {
    const v = texto(clave)
    return v !== undefined && (permitidos as readonly string[]).includes(v) ? (v as T) : porDefecto
  }

  /** Todos los valores de un filtro repetible (`?anio=2025&anio=2026`), sin vacíos ni repetidos. */
  function textos(clave: string): string[] {
    const v = route.query[clave]
    const lista = (Array.isArray(v) ? v : [v]).filter((x): x is string => typeof x === 'string' && x !== '')
    return [...new Set(lista)]
  }
  function numeros(clave: string): number[] {
    return textos(clave)
      .map(Number)
      .filter((n) => Number.isInteger(n))
  }
  const lista = <T>(v: T[]): T[] | undefined => (v.length ? v : undefined)

  const comunes = computed<FiltrosComunes>(() => ({
    anio: lista(numeros('anio')),
    mes: lista(numeros('mes')),
    grupo: lista(textos('grupo')),
    patologia_key: lista(numeros('patologia_key')),
    obra_social_key: lista(numeros('obra_social_key')),
  }))

  const hayFiltros = computed(() => COMUNES.some((k) => route.query[k] !== undefined))

  /** Cambia parámetros de la query (undefined o null los quita) con push: Atrás deshace el cambio. */
  function poner(cambios: Record<string, string | number | (string | number)[] | null | undefined>): void {
    const query: LocationQuery = { ...route.query }
    for (const [k, v] of Object.entries(cambios)) {
      if (Array.isArray(v)) {
        if (v.length) query[k] = v.map(String)
        else delete query[k]
      } else if (v === null || v === undefined || v === '') delete query[k]
      else query[k] = String(v)
    }
    void router.push({ query })
  }

  function limpiar(): void {
    poner(Object.fromEntries(COMUNES.map((k) => [k, undefined])))
  }

  async function cargarOpciones(): Promise<void> {
    if (opciones.value) return
    pedido ??= biApi
      .filtros()
      .then((r) => {
        opciones.value = r
      })
      .catch((e: unknown) => {
        if (tipoError(e) === 'dw') dwCaido.value = true
        throw e
      })
      .finally(() => {
        pedido = null
      })
    await pedido
  }

  return { comunes, hayFiltros, numero, texto, textos, opcion, poner, limpiar, opciones, cargarOpciones }
}
