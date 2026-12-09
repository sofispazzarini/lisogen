import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import CargarVariantes from '@/views/bioinformatico/CargarVariantes.vue'
import { fetchFalso, respuesta } from './setup'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

it('busca variantes por nomenclatura, permite reintentar la página y conserva la clasificación elegida', async () => {
  const catalogo = Array.from({ length: 21 }, (_, i) => ({
    nomenclatura: `c.${i + 10}A>T`, id_externo: String(i),
  }))
  fetchFalso.mockReset()
  fetchFalso
    .mockResolvedValueOnce(respuesta(200, {
      codigo: 'EST-2026-000002',
      genes: [{ simbolo: 'GAA' }],
      patologias: ['Pompe'],
      tomado_por_mi: true,
    }))
    .mockResolvedValueOnce(respuesta(200, catalogo))
    .mockResolvedValueOnce(respuesta(502, { code: 'APIGEN_NO_DISPONIBLE', message: 'Apigen no está disponible.' }))
    .mockResolvedValueOnce(respuesta(200, catalogo.slice(20)))
    .mockResolvedValueOnce(respuesta(200, catalogo.slice(0, 1)))

  const vista = mount(CargarVariantes, { props: { id: '2' } })
  const boton = (texto: string) => vista.findAll('button').find((b) => b.text() === texto)!
  await flushPromises()
  await boton('GAA').trigger('click')
  await flushPromises()
  expect(vista.findAll('select option')).toHaveLength(21)

  await boton('Siguiente').trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('Apigen no está disponible.')
  await boton('Reintentar').trigger('click')
  await flushPromises()
  const urls = fetchFalso.mock.calls.map(([req]) => new URL((req as Request).url))
  expect(urls[2]!.searchParams.get('offset')).toBe('20')
  expect(urls[3]!.href).toBe(urls[2]!.href)

  await vista.get('input[type="search"]').setValue('c.10')
  await vista.get('form').trigger('submit')
  await flushPromises()
  const busqueda = new URL((fetchFalso.mock.lastCall![0] as Request).url)
  expect(busqueda.searchParams.get('q')).toBe('c.10')
  expect(busqueda.searchParams.get('offset')).toBe('0')

  await vista.get('select').setValue('c.10A>T')
  expect(boton('Agregar Variante').attributes('disabled')).toBeDefined()
  await vista.get('input[value="BENIGNA"]').setValue(true)
  await boton('Agregar Variante').trigger('click')
  expect(vista.text()).toContain('c.10A>T · Benigna')
  expect(vista.text()).toContain('Copias de c.10A>T')
  expect(vista.text()).not.toContain('Resultado previsto')
  vista.unmount()
})

it('envía patologias_sin_resolver_por_vus y conserva la selección ante discrepancia y reintento', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fetchFalso.mockReset()
  fetchFalso
    .mockResolvedValueOnce(respuesta(200, {
      codigo: 'EST-2026-000010',
      genes: [
        { simbolo: 'GLA', origen: 'API_PATOLOGIA', patologia: 'Fabry' },
        { simbolo: 'GAA', origen: 'API_PATOLOGIA', patologia: 'Pompe' },
      ],
      patologias: ['Fabry', 'Pompe'],
      patologias_estudio: [
        { id: 1, nombre: 'Fabry' },
        { id: 2, nombre: 'Pompe' },
      ],
      tomado_por_mi: true,
    }))
    .mockResolvedValueOnce(respuesta(200, [
      { nomenclatura: 'c.644A>G', id_externo: 'VAR-GLA-1', clasificacion_apigen: 'patogenica' },
    ]))
    .mockResolvedValueOnce(respuesta(200, [
      { nomenclatura: 'c.123A>T', id_externo: 'VAR-GAA-2', clasificacion_apigen: 'benigna' },
    ]))
    // 1er intento: 502 transitorio (conserva selección al reintentar)
    .mockResolvedValueOnce(respuesta(502, { code: 'APIGEN_NO_DISPONIBLE', message: 'Apigen caído.' }))
    // 2do intento: 409 discrepancia con Apigen (conserva selección al aceptar diferencias)
    .mockResolvedValueOnce(respuesta(409, {
      code: 'CLASIFICACION_DISCREPANTE',
      message: 'Revisá las diferencias.',
      huella: 'a'.repeat(64),
      diferencias: [{
        gen: 'GAA',
        nomenclatura: 'c.123A>T',
        clasificacion: 'SIGNIFICADO_INCIERTO',
        clasificacion_apigen: 'benigna',
      }],
    }))
    // 3er intento: confirmación exitosa
    .mockResolvedValueOnce(respuesta(200, {
      tipo: null,
      formato: 'POR_PATOLOGIA',
      patologias: [
        { patologia_id: 1, nombre: 'Fabry', codigo: 'FABRY', grupo_id: null, resultado: 'POSITIVO', sin_resolver_por_vus: false },
        { patologia_id: 2, nombre: 'Pompe', codigo: 'POMPE', grupo_id: null, resultado: 'NEGATIVO', sin_resolver_por_vus: true },
      ],
      confirmado_at: '2026-12-08T12:00:00Z',
      variantes: [],
      pdf_url: '/res.pdf',
    }))

  const vista = mount(CargarVariantes, { props: { id: '10' } })
  const boton = (texto: string) => vista.findAll('button').find((b) => b.text().trim() === texto)!
  await flushPromises()

  // Cargar variante patogénica en GLA (Fabry)
  await boton('GLA').trigger('click')
  await flushPromises()
  await vista.get('select').setValue('c.644A>G')
  await vista.get('input[value="PATOGENICA"]').setValue(true)
  await boton('Agregar Variante').trigger('click')

  // Cargar VUS en GAA (Pompe)
  await boton('GAA').trigger('click')
  await flushPromises()
  await vista.get('select').setValue('c.123A>T')
  await vista.get('input[value="SIGNIFICADO_INCIERTO"]').setValue(true)
  await boton('Agregar Variante').trigger('click')

  // Marcar sólo Pompe como sin resolver por VUS
  const checks = vista.findAll('input[type="checkbox"]')
  expect(checks).toHaveLength(2)
  await checks[1]!.setValue(true)

  // 1er intento → 502
  await boton('Confirmar Resultado').trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('Apigen caído.')
  expect((checks[1]!.element as HTMLInputElement).checked).toBe(true)

  // 2do intento (reintento) → 409 discrepancia
  await boton('Confirmar Resultado').trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('Aceptar diferencias y confirmar')
  expect((checks[1]!.element as HTMLInputElement).checked).toBe(true)

  // 3er intento (aceptar discrepancia) → 200
  await boton('Aceptar diferencias y confirmar').trigger('click')
  await flushPromises()

  const envios = fetchFalso.mock.calls
    .map(([req]) => req as Request)
    .filter((req) => req.method === 'POST')
  expect(envios).toHaveLength(3)
  const cuerpos = await Promise.all(envios.map((r) => r.clone().json()))
  expect(cuerpos[0].patologias_sin_resolver_por_vus).toEqual([2])
  expect(cuerpos[1].patologias_sin_resolver_por_vus).toEqual([2])
  expect(cuerpos[2].patologias_sin_resolver_por_vus).toEqual([2])
  expect(cuerpos[2].aceptar_discrepancias).toBe('a'.repeat(64))
  vista.unmount()
})
