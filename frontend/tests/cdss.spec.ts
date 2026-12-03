import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PanelCdss from '@/components/PanelCdss.vue'
import GerenteCdss from '@/views/gerente/Cdss.vue'
import AltaPaciente from '@/views/medico/AltaPaciente.vue'
import { fetchFalso, respuesta } from './setup'

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))

beforeEach(() => {
  fetchFalso.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('PanelCdss', () => {
  it('muestra sugerencia, empates, ranking y emite aplicar/reintentar', async () => {
    const w = mount(PanelCdss, {
      props: {
        seleccionable: true,
        patologiaSeleccionadaId: null,
        resultado: {
          compatible: true,
          estrategia: 'MAYOR_CANTIDAD_CARDINALES',
          patologias: [
            { codigo: 'FABRY', nombre: 'Enfermedad de Fabry', patologia_id: 1 },
            { codigo: 'GAUCHER', nombre: 'Enfermedad de Gaucher', patologia_id: 4 },
          ],
          ranking: [
            { codigo: 'FABRY', puntaje: 1, cardinales_coincidentes: 1, sintomas_coincidentes: 2 },
            { codigo: 'GAUCHER', puntaje: 1, cardinales_coincidentes: 1, sintomas_coincidentes: 1 },
          ],
          mensaje: null,
        },
      },
    })
    expect(w.text()).toContain('empate')
    expect(w.text()).toContain('Enfermedad de Fabry')
    expect(w.text()).toContain('Mayor cantidad de síntomas cardinales')
    expect(w.text()).toContain('No constituye un diagnóstico confirmado')

    await w.findAll('button').find((b) => b.text() === 'Aplicar al diagnóstico')!.trigger('click')
    expect(w.emitted('aplicar')).toEqual([[1]])

    await w.setProps({ resultado: null, error: 'Servicio caído' })
    expect(w.text()).toContain('Servicio caído')
    await w.findAll('button').find((b) => b.text() === 'Reintentar')!.trigger('click')
    expect(w.emitted('reintentar')).toHaveLength(1)
    w.unmount()
  })

  it('muestra aviso cuando no es compatible con patologías lisosomales', () => {
    const w = mount(PanelCdss, {
      props: {
        resultado: {
          compatible: false,
          estrategia: 'MENOR_DIFERENCIA',
          patologias: [],
          ranking: [],
          mensaje: 'no compatible con patologías lisosomales',
        },
      },
    })
    expect(w.text()).toContain('no compatible con patologías lisosomales')
    expect(w.find('table').exists()).toBe(false)
    w.unmount()
  })
})

describe('AltaPaciente con CDSS automático', () => {
  it('consulta al CDSS automáticamente tras agregar un síntoma y permite aplicarlo', async () => {
    vi.useFakeTimers()
    fetchFalso.mockImplementation(async (req) => {
      const url = new URL((req as Request).url)
      if (url.pathname === '/medico/patologias') {
        return respuesta(200, [
          {
            id: 1,
            nombre: 'Fabry',
            es_pompe: false,
            sintoma_cardinal: { concept_id: 79256006, termino: 'Acroparestesia' },
            secundarios: [
              { concept_id: 29738008, termino: 'Proteinuria' },
              { concept_id: 254788004, termino: 'Angioqueratoma cutáneo' },
            ],
            genes: ['GLA'],
          },
        ])
      }
      if (url.pathname === '/medico/obras-sociales') return respuesta(200, [])
      if (url.pathname === '/medico/snomed') {
        return respuesta(200, [{ concept_id: 79256006, termino: 'Acroparestesia' }])
      }
      if (url.pathname === '/medico/cdss/diagnostico') {
        return respuesta(200, {
          compatible: true,
          estrategia: 'MAYOR_CANTIDAD_CARDINALES',
          patologias: [{ codigo: 'FABRY', nombre: 'Enfermedad de Fabry', patologia_id: 1 }],
          ranking: [{ codigo: 'FABRY', puntaje: 1, cardinales_coincidentes: 1, sintomas_coincidentes: 1 }],
          mensaje: null,
        })
      }
      return respuesta(404, {})
    })

    const vista = mount(AltaPaciente, { global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()

    await vista.get('input[type="search"]').setValue('acr')
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()

    await vista.get('button.opcion').trigger('click')
    await vi.advanceTimersByTimeAsync(450)
    await flushPromises()

    expect(vista.text()).toContain('Enfermedad de Fabry')
    await vista.findAll('button').find((b) => b.text() === 'Aplicar al diagnóstico')!.trigger('click')
    expect((vista.findAll('select')[1]!.element as HTMLSelectElement).value).toBe('1')
    expect(vista.text()).toContain('Los síntomas validan el diagnóstico presuntivo.')
    vista.unmount()
  })
})

describe('Gerente CDSS', () => {
  it('muestra el estado de salud y permite guardar una nueva estrategia', async () => {
    fetchFalso.mockImplementation(async (req) => {
      const r = req as Request
      const url = new URL(r.url)
      if (url.pathname === '/gerente/cdss' && r.method === 'GET') {
        return respuesta(200, {
          modo: 'api',
          cliente: 'Grupo 3',
          estrategia: 'MAYOR_CANTIDAD_CARDINALES',
          estrategias: [
            { codigo: 'MAYOR_CANTIDAD_CARDINALES', descripcion: 'Gana por cardinales.' },
            { codigo: 'MENOR_DIFERENCIA', descripcion: 'Gana por menor diferencia.' },
          ],
          salud: { disponible: true, status: 'ok', db: 'ok', detalle: null },
        })
      }
      if (url.pathname === '/gerente/cdss/patologias') return respuesta(200, [])
      if (url.pathname === '/gerente/cdss/estrategia' && r.method === 'PUT') {
        return respuesta(200, { cliente: 'Grupo 3', estrategia: 'MENOR_DIFERENCIA' })
      }
      return respuesta(404, {})
    })

    const vista = mount(GerenteCdss)
    await flushPromises()

    expect(vista.text()).toContain('Grupo 3')
    expect(vista.text()).toContain('Disponible')
    await vista.get('input[value="MENOR_DIFERENCIA"]').setValue(true)
    await vista.get('form').trigger('submit')
    await flushPromises()

    expect(vista.text()).toContain('Estrategia actualizada para todo el grupo.')
    vista.unmount()
  })
})
