import { onScopeDispose, ref, watch, type Ref } from 'vue'
import { api, ok, type Esquemas } from '@/api/cliente'
import { mensajeDeError } from '@/utils/composables'

export type EstrategiaCdss = Esquemas['CdssDiagnosticoSalida']['estrategia']

export const ETIQUETA_ESTRATEGIA: Record<EstrategiaCdss, string> = {
  MAYOR_CANTIDAD_SINTOMAS: 'Mayor cantidad de síntomas',
  MAYOR_CANTIDAD_CARDINALES: 'Mayor cantidad de síntomas cardinales',
  MENOR_DIFERENCIA: 'Menor diferencia',
}

export const NOMBRE_PATOLOGIA_CDSS: Record<string, string> = {
  FABRY: 'Enfermedad de Fabry',
  POMPE: 'Enfermedad de Pompe',
  GAUCHER: 'Enfermedad de Gaucher',
  ASMD: 'Deficiencia de esfingomielinasa ácida (ASMD)',
  MPS1: 'Mucopolisacaridosis tipo I (MPS 1)',
}

/**
 * Consulta automática al CDSS cuando cambian los síntomas SNOMED (debounce de 400 ms, sin botón).
 * Descarta respuestas viejas si la lista volvió a cambiar mientras se esperaba la respuesta.
 */
export function usarCdssAutomatico(sintomas: Ref<Esquemas['Concepto'][]>, esperaMs = 400) {
  const resultado = ref<Esquemas['CdssDiagnosticoSalida'] | null>(null)
  const cargando = ref(false)
  const error = ref<string | null>(null)
  let temporizador: ReturnType<typeof setTimeout> | null = null
  let solicitudId = 0

  function cancelarPendiente(): void {
    if (temporizador) {
      clearTimeout(temporizador)
      temporizador = null
    }
  }

  async function consultar(ids: number[]): Promise<void> {
    const miId = ++solicitudId
    cargando.value = true
    error.value = null
    try {
      const r = await ok(api.POST('/medico/cdss/diagnostico', { body: { sintomas: ids } }))
      if (miId !== solicitudId) return
      resultado.value = r
    } catch (e) {
      if (miId !== solicitudId) return
      resultado.value = null
      error.value = mensajeDeError(e)
    } finally {
      if (miId === solicitudId) cargando.value = false
    }
  }

  watch(
    () => sintomas.value.map((s) => s.concept_id),
    (ids) => {
      cancelarPendiente()
      if (!ids.length) {
        solicitudId++
        resultado.value = null
        error.value = null
        cargando.value = false
        return
      }
      const unicos = [...new Set(ids)]
      temporizador = setTimeout(() => {
        temporizador = null
        void consultar(unicos)
      }, esperaMs)
    },
  )

  function reintentar(): void {
    const ids = [...new Set(sintomas.value.map((s) => s.concept_id))]
    if (!ids.length) return
    cancelarPendiente()
    void consultar(ids)
  }

  onScopeDispose(() => {
    cancelarPendiente()
    solicitudId++
  })

  return { resultado, cargando, error, reintentar }
}
