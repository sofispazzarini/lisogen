import { flushPromises, mount } from '@vue/test-utils'
import OrdenDelDia from '@/views/transportista/OrdenDelDia.vue'
import { fetchFalso, respuesta } from './setup'

it.each([
  ['ORDEN_DIA_NO_HABIL', 'No se genera Orden del Día los fines de semana ni los feriados.'],
  ['ORDEN_PENDIENTE', 'La Orden del Día todavía está pendiente de generación.'],
  ['ORDEN_SIN_MUESTRAS', 'Al generar la Orden del Día no había muestras listas en tu provincia.'],
  ['ORDEN_GENERACION_FALLIDA', 'Falló la generación de la Orden del Día. Consultá con el Laboratorio.'],
])('muestra el motivo %s y permite volver a consultar', async (code, message) => {
  fetchFalso.mockReset()
  fetchFalso.mockResolvedValueOnce(respuesta(404, { code, message }))
  fetchFalso.mockResolvedValueOnce(respuesta(200, {
    fecha: '2026-12-09',
    provincia: 'CABA',
    paradas: [],
    destino: { nombre: 'Laboratorio Central', direccion: 'Calle 1', latitud: 0, longitud: 0 },
    llegada_lab_at: null,
    muestras_en_camino: 0,
  }))
  const vista = mount(OrdenDelDia, { global: { stubs: ['MapaLeaflet', 'RouterLink'] } })
  await flushPromises()
  expect(vista.text()).toContain(message)
  await vista.get('button').trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('CABA')
  expect(vista.text()).not.toContain(message)
  vista.unmount()
})
