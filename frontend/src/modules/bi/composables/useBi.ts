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

/** Alguna llamada del tablero respondió 503: BiLayout muestra un solo aviso y esconde la página. */
export const dwCaido = ref(false)

/** "Reintentar" del aviso: cada página (y los filtros) vuelven a pedir sus datos. */
export const reintentos = ref(0)

export function reintentar(): void {
  dwCaido.value = false
  reintentos.value++
}

export function tipoError(e: unknown): TipoError {
  if (e instanceof ErrorApi && e.status === 503) return 'dw'
  if (e instanceof ErrorApi && e.status === 403) return 'permiso'
  return 'otro'
}

export function useBi<Q, T extends object>(
  query: () => Q,
  cargar: (q: Q) => Promise<T>,
): { datos: Ref<T | null>; cargando: Ref<boolean>; error: Ref<TipoError | null>; mensajeError: Ref<string | null> } {
  const datos = shallowRef<T | null>(null) as Ref<T | null>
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
      // Las páginas traen el corte en meta; /etl, arriba de todo.
      const conCorte = r as { meta?: { corte?: string | null }; corte?: string | null }
      corteActual.value = (conCorte.meta ? conCorte.meta.corte : conCorte.corte) ?? null
      dwCaido.value = false
    } catch (e) {
      if (id !== ultimo) return
      error.value = tipoError(e)
      if (error.value === 'dw') dwCaido.value = true
    } finally {
      if (id === ultimo) cargando.value = false
    }
  }

  watch(
    () => [JSON.stringify(query()), reintentos.value],
    () => void traer(query()),
    { immediate: true },
  )

  const mensajeError = computed(() => (error.value ? MENSAJES[error.value] : null))
  return { datos, cargando, error, mensajeError }
}

/** Serie vacía o ausente. */
export function vacia(serie: readonly unknown[] | null | undefined): boolean {
  return !serie || serie.length === 0
}
