import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import MiTurno from '@/views/paciente/MiTurno.vue'
import SacarTurno from '@/views/paciente/SacarTurno.vue'
import { isoDiaAR, sumarDias } from '@/utils/formato'
import { fetchFalso, respuesta } from './setup'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ query: {} }),
}))

const global = { stubs: ['MapaLeaflet', 'RouterLink'] }
const centros = [1, 2].map((id) => ({
  id, nombre: `Centro ${id}`, provincia: 'CABA', direccion: 'Calle 1', latitud: '0', longitud: '0',
}))

function agenda(hora: string): Response {
  return respuesta(200, { slots: [{ inicio: `2026-12-09T${hora}:00-03:00`, libre: true }] })
}

beforeEach(() => {
  fetchFalso.mockReset()
  setActivePinia(createPinia())
})

afterEach(() => vi.useRealTimers())

it('ignora respuestas fuera de orden e invalida el horario al cambiar el centro o la fecha', async () => {
  const responder: Array<(r: Response) => void> = []
  fetchFalso.mockImplementation(async (request) => {
    const path = new URL((request as Request).url).pathname
    if (path.endsWith('/agenda')) return new Promise((resolve) => responder.push(resolve))
    return respuesta(200, path.endsWith('/centros') ? centros : { estado: 'PAGADO' })
  })
  const vista = mount(SacarTurno, { props: { id: '1' }, global })
  await flushPromises()
  const combo = vista.get('select')
  await combo.setValue(1)
  await combo.setValue(2)
  await combo.setValue(1)
  expect(vista.get('button.boton--primario').attributes('disabled')).toBeDefined()

  responder[2]!(agenda('11:00'))
  await flushPromises()
  await vista.get('.slot').trigger('click')
  responder[1]!(agenda('10:30'))
  responder[0]!(agenda('10:00'))
  await flushPromises()
  expect(vista.get('.slot').text()).toBe('11:00')
  expect(vista.get('button.boton--primario').attributes('disabled')).toBeUndefined()

  await vista.get('input[type=date]').setValue(sumarDias(isoDiaAR(new Date()), 2))
  expect(vista.find('.slot').exists()).toBe(false)
  expect(vista.get('button.boton--primario').attributes('disabled')).toBeDefined()
  vista.unmount()
})

it('muestra el error de conexión y reintenta con la selección actual', async () => {
  let intentos = 0
  const consultas: string[] = []
  fetchFalso.mockImplementation(async (request) => {
    const url = new URL((request as Request).url)
    if (url.pathname.endsWith('/agenda')) {
      consultas.push(url.pathname + url.search)
      if (++intentos === 1) throw new Error('red caída')
      return agenda('13:00')
    }
    return respuesta(200, url.pathname.endsWith('/centros') ? centros : { estado: 'PAGADO' })
  })
  const vista = mount(SacarTurno, { props: { id: '1' }, global })
  await flushPromises()
  await vista.get('select').setValue(2)
  await flushPromises()
  expect(vista.text()).toContain('Revisá tu conexión')
  expect(vista.find('.slot').exists()).toBe(false)
  expect(vista.get('button.boton--primario').attributes('disabled')).toBeDefined()
  await vista.findAll('button').find((b) => b.text() === 'Reintentar')!.trigger('click')
  await flushPromises()
  expect(consultas).toEqual([expect.stringContaining('/2/agenda?fecha='), consultas[0]])
  expect(vista.get('.slot').text()).toBe('13:00')
  vista.unmount()
})

it('retira la acción de cancelar al llegar la hora de inicio', async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] })
  vi.setSystemTime(new Date('2026-12-09T09:59:59-03:00'))
  fetchFalso.mockImplementation(async (request) => respuesta(
    200,
    (request as Request).url.endsWith('/centros') ? [] : {
      id: 1, estado: 'RESERVADO', inicio: '2026-12-09T10:00:00-03:00',
    },
  ))
  const vista = mount(MiTurno, { props: { id: '1' }, global })
  await flushPromises()
  expect(vista.get('button').text()).toBe('Cancelar Turno')
  await vi.advanceTimersByTimeAsync(1000)
  expect(vista.find('button').exists()).toBe(false)
  vista.unmount()
})
