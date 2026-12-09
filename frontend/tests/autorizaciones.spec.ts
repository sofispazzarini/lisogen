import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import Autorizaciones from '@/views/administrativo/Autorizaciones.vue'
import { fetchFalso, respuesta } from './setup'

const estudioPendiente = {
  id: 9,
  codigo: 'EST-2026-000009',
  tipo: 'EXOMA',
  estado: 'PENDIENTE_AUTORIZACION',
  estado_etiqueta: 'Pendiente de Autorización',
  urgente: false,
  created_at: '2026-12-09T12:00:00Z',
  paciente: { id: 1, nombre_completo: 'Martín Ibarra' },
  medico_tratante: { id: 2, nombre_completo: 'Lucía Ferreyra' },
  patologias: ['Fabry'],
  version: 1,
}

const reautorizacion = {
  id: 3,
  estudio_id: 9,
  estudio_codigo: 'EST-2026-000009',
  paciente: 'Martín Ibarra',
  estado: 'PENDIENTE',
  cobertura_pct: '70.00',
  created_at: '2026-12-09T12:05:00Z',
  decision_judicial_url: '/judicial.pdf',
}

async function montarConReautorizacion() {
  fetchFalso.mockReset()
  fetchFalso
    .mockResolvedValueOnce(respuesta(200, [estudioPendiente]))
    .mockResolvedValueOnce(respuesta(200, [reautorizacion]))
  const vista = mount(Autorizaciones, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return vista
}

const botonAutorizar = (vista: ReturnType<typeof mount>) =>
  vista.findAll('button').find((b) => b.text().trim() === 'Autorizar')!

describe('Autorizaciones (reautorización judicial)', () => {
  it('acepta porcentaje numérico (100%) sin TypeError y envía el porcentaje en el cuerpo', async () => {
    const vista = await montarConReautorizacion()
    fetchFalso
      .mockResolvedValueOnce(respuesta(200, { ok: true }))
      .mockResolvedValueOnce(respuesta(200, []))
      .mockResolvedValueOnce(respuesta(200, []))

    const input = vista.get('input[type="number"]')
    await input.setValue(100)
    await botonAutorizar(vista).trigger('click')
    await flushPromises()

    const post = fetchFalso.mock.calls.map(([r]) => r as Request).find((r) => r.method === 'POST')!
    expect(await post.clone().json()).toEqual({ porcentaje: '100' })
    expect(vista.text()).toContain('cobertura del 100%')
    vista.unmount()
  })

  it('acepta porcentaje numérico decimal (85.5)', async () => {
    const vista = await montarConReautorizacion()
    fetchFalso
      .mockResolvedValueOnce(respuesta(200, { ok: true }))
      .mockResolvedValueOnce(respuesta(200, []))
      .mockResolvedValueOnce(respuesta(200, []))

    await vista.get('input[type="number"]').setValue(85.5)
    await botonAutorizar(vista).trigger('click')
    await flushPromises()

    const post = fetchFalso.mock.calls.map(([r]) => r as Request).find((r) => r.method === 'POST')!
    expect(await post.clone().json()).toEqual({ porcentaje: '85.5' })
    expect(vista.text()).toContain('cobertura del 85.5%')
    vista.unmount()
  })

  it('con campo vacío no envía porcentaje y conserva la cobertura del Presupuesto', async () => {
    const vista = await montarConReautorizacion()
    fetchFalso
      .mockResolvedValueOnce(respuesta(200, { ok: true }))
      .mockResolvedValueOnce(respuesta(200, []))
      .mockResolvedValueOnce(respuesta(200, []))

    await botonAutorizar(vista).trigger('click')
    await flushPromises()

    const post = fetchFalso.mock.calls.map(([r]) => r as Request).find((r) => r.method === 'POST')!
    expect(await post.clone().text()).toBe('')
    expect(vista.text()).toContain('Autorización del Estudio EST-2026-000009 registrada.')
    expect(vista.text()).not.toContain('cobertura del')
    vista.unmount()
  })

  it('con 0% envía "0" explícitamente y muestra el error de validación del backend', async () => {
    const vista = await montarConReautorizacion()
    fetchFalso.mockResolvedValueOnce(
      respuesta(422, { code: 'DATOS_INVALIDOS', message: 'El porcentaje debe ser mayor a 0.' }),
    )

    await vista.get('input[type="number"]').setValue(0)
    await botonAutorizar(vista).trigger('click')
    await flushPromises()

    const post = fetchFalso.mock.calls.map(([r]) => r as Request).find((r) => r.method === 'POST')!
    expect(await post.clone().json()).toEqual({ porcentaje: '0' })
    expect(vista.text()).toContain('El porcentaje debe ser mayor a 0.')
    vista.unmount()
  })

  it.each([101, -5])('con valor inválido (%s) no lanza excepción y muestra el error del backend', async (valor) => {
    const vista = await montarConReautorizacion()
    fetchFalso.mockResolvedValueOnce(
      respuesta(422, { code: 'DATOS_INVALIDOS', message: 'Porcentaje fuera de rango.' }),
    )

    await vista.get('input[type="number"]').setValue(valor)
    await botonAutorizar(vista).trigger('click')
    await flushPromises()

    const post = fetchFalso.mock.calls.map(([r]) => r as Request).find((r) => r.method === 'POST')!
    expect(await post.clone().json()).toEqual({ porcentaje: String(valor) })
    expect(vista.text()).toContain('Porcentaje fuera de rango.')
    vista.unmount()
  })
})
