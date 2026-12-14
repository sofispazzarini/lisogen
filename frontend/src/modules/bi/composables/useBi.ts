/** Pide una página del tablero cada vez que cambia su query (filtros o drill) y expone carga, error y datos.
 *  Si llega una respuesta vieja después de una nueva, se descarta. */
import { computed, ref, shallowRef, watch, type Ref } from 'vue'
import { ErrorApi } from '@/api/cliente'

export const MENSAJES = {
  dw: 'El Data Warehouse no está disponible. Corré el ETL.',
  permiso: 'No tenés permisos para ver el tablero.',
  otro: 'No pudimos cargar el tablero. Probá de nuevo en un momento.',
  vacio: 'No hay datos para estos filtros.',
} as const

export type TipoError = 'dw' | 'permiso' | 'otro'

/** Fecha de corte de la última respuesta (la muestra el encabezado del tablero). */
export const corteActual = ref<string | null>(null)

export function tipoError(e: unknown): TipoError {
  if (e instanceof ErrorApi && e.status === 503) return 'dw'
  if (e instanceof ErrorApi && e.status === 403) return 'permiso'
  return 'otro'
}

export function useBi<Q, T extends { meta: { corte?: string | null } }>(
  query: () => Q,
  cargar: (q: Q) => Promise<T>,
): { datos: Ref<T | null>; cargando: Ref<boolean>; error: Ref<TipoError | null>; mensajeError: Ref<string | null> } {
  const datos = shallowRef<T | null>(null)
  const cargando = ref(true)
  const error = ref<TipoError | null>(null)
  let ultimo = 0

  async function traer(q: Q): Promise<void> {
    const id = ++ultimo
    cargando.value = true
    error.value = null
    try {
      const r = await cargar(q)
      if (id !== ultimo) return
      datos.value = r
      corteActual.value = r.meta.corte ?? null
    } catch (e) {
      if (id !== ultimo) return
      error.value = tipoError(e)
    } finally {
      if (id === ultimo) cargando.value = false
    }
  }

  watch(() => JSON.stringify(query()), () => void traer(query()), { immediate: true })

  const mensajeError = computed(() => (error.value ? MENSAJES[error.value] : null))
  return { datos, cargando, error, mensajeError }
}

/** Serie vacía o ausente. */
export function vacia(serie: readonly unknown[] | null | undefined): boolean {
  return !serie || serie.length === 0
}
