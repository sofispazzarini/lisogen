import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import Pagar from '@/views/paciente/Pagar.vue'
import { fetchFalso, respuesta } from './setup'

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))

it('muestra el pago simulado en USD y el importe de prueba de Mercado Pago en ARS', async () => {
  fetchFalso.mockImplementation(async (request) => {
    const url = new URL((request as Request).url)
    if (url.pathname.endsWith('/mercadopago')) {
      return respuesta(200, {
        estado: 'disponible',
        cotizacion_token: 'cotizacion-prueba',
        cotizacion: {
          monto_usd: '500.00', monto_ars: '750000.00', ars_por_usd: '1500.00', fuente: 'respaldo', fecha: null,
        },
      })
    }
    if (url.pathname.endsWith('/cupones')) return respuesta(200, [])
    return respuesta(200, {
      estado: 'POR_PAGAR',
      presupuesto: {
        cantidad_genes: 1, monto_base_usd: '500.00', monto_a_pagar_usd: '500.00', modalidad: 'PARTICULAR',
      },
    })
  })
  const vista = mount(Pagar, { props: { id: '3' }, global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  const texto = vista.text()
  expect(texto).toMatch(/Simular pago en efectivo de USD\s+500,00/)
  expect(texto).toMatch(/Pagar ARS\s+750\.000,00 con Mercado Pago/)
  expect(texto).toContain('Cotización de respaldo para la prueba')
  vista.unmount()
})

it('habilita el efectivo solo cuando se confirma la cancelación de Mercado Pago', async () => {
  const referencia = 'b35ccaaa-33ed-43c1-9cf0-dc7930b4de7c'
  const pendiente = { estado: 'pendiente', intento_referencia: referencia }
  let cancelaciones = 0
  fetchFalso.mockImplementation(async (request) => {
    const req = request as Request
    const ruta = new URL(req.url).pathname
    if (ruta.endsWith('/mercadopago/cancelar')) {
      expect(await req.json()).toEqual({ intento_referencia: referencia })
      cancelaciones++
      return respuesta(200, cancelaciones === 1 ? pendiente : { estado: 'disponible' })
    }
    if (ruta.endsWith('/mercadopago')) return respuesta(200, pendiente)
    if (ruta.endsWith('/cupones')) return respuesta(200, [])
    return respuesta(200, {
      estado: 'POR_PAGAR',
      presupuesto: {
        cantidad_genes: 1, monto_base_usd: '500.00', monto_a_pagar_usd: '500.00', modalidad: 'PARTICULAR',
      },
    })
  })
  const vista = mount(Pagar, { props: { id: '3' }, global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  const cancelar = () => vista.findAll('button').find((b) => b.text().startsWith('Cancelar Mercado Pago'))!
  expect(vista.text()).not.toContain('Simular pago en efectivo')
  await cancelar().trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('La cancelación sigue sin confirmarse')
  expect(vista.text()).not.toContain('Simular pago en efectivo')
  await cancelar().trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('Simular pago en efectivo')
  vista.unmount()
})

it('explica el rechazo y permite probar efectivo sin registrar otro pago', async () => {
  const pendiente = { estado: 'pendiente', intento_referencia: 'b35ccaaa-33ed-43c1-9cf0-dc7930b4de7c' }
  fetchFalso.mockImplementation(async (request) => {
    const ruta = new URL((request as Request).url).pathname
    if (ruta.endsWith('/mercadopago/cancelar')) return respuesta(200, { ...pendiente, cancelacion_rechazada: true })
    if (ruta.endsWith('/mercadopago')) return respuesta(200, pendiente)
    if (ruta.endsWith('/cupones')) return respuesta(200, [])
    return respuesta(200, {
      estado: 'POR_PAGAR',
      presupuesto: {
        cantidad_genes: 1, monto_base_usd: '500.00', monto_a_pagar_usd: '500.00', modalidad: 'PARTICULAR',
      },
    })
  })
  const vista = mount(Pagar, { props: { id: '3' }, global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  const boton = (texto: string) => vista.findAll('button').find((b) => b.text().startsWith(texto))
  await boton('Cancelar Mercado Pago')!.trigger('click')
  await flushPromises()
  expect(vista.text()).toContain('Mercado Pago rechazó la cancelación')
  expect(boton('Cancelar Mercado Pago')).toBeUndefined()
  expect(boton('Verificar estado')).toBeDefined()
  const llamadas = fetchFalso.mock.calls.length
  await boton('Probar efectivo simulado')!.trigger('click')
  expect(vista.text()).toMatch(/Simulación de USD\s+500,00 completada/)
  expect(vista.text()).toContain('El estudio sigue Por pagar')
  expect(fetchFalso.mock.calls).toHaveLength(llamadas)
  vista.unmount()
})

it('abre Mercado Pago en una pestaña nueva y verifica el pago automáticamente al volver', async () => {
  const checkoutUrl = 'https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id=prueba-123'
  let pagado = false
  let verificaciones = 0
  const ventanaFalsa = {
    opener: window as Window | null,
    closed: false,
    location: { href: '' },
    close: vi.fn(),
  }
  const openSpy = vi.spyOn(window, 'open').mockReturnValue(ventanaFalsa as unknown as Window)

  fetchFalso.mockImplementation(async (request) => {
    const req = request as Request
    const ruta = new URL(req.url).pathname
    if (ruta.endsWith('/mercadopago') && req.method === 'POST') {
      return respuesta(200, {
        estado: 'pendiente',
        intento_referencia: 'ref-nueva-pestana',
        checkout_url: checkoutUrl,
      })
    }
    if (ruta.endsWith('/mercadopago/verificar') && req.method === 'POST') {
      verificaciones++
      pagado = true
      return respuesta(200, { estado: 'acreditado', intento_referencia: 'ref-nueva-pestana' })
    }
    if (ruta.endsWith('/mercadopago')) {
      return respuesta(200, {
        estado: 'disponible',
        cotizacion_token: 'cotizacion-prueba',
        cotizacion: {
          monto_usd: '500.00', monto_ars: '750000.00', ars_por_usd: '1500.00', fuente: 'oficial', fecha: null,
        },
      })
    }
    if (ruta.endsWith('/cupones')) return respuesta(200, [])
    return respuesta(200, {
      estado: pagado ? 'PAGADO' : 'POR_PAGAR',
      presupuesto: {
        cantidad_genes: 1, monto_base_usd: '500.00', monto_a_pagar_usd: '500.00', modalidad: 'PARTICULAR', pagado,
      },
    })
  })

  try {
    const vista = mount(Pagar, { props: { id: '3' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    const botonMp = vista.findAll('button').find((b) => b.text().includes('con Mercado Pago'))!
    await botonMp.trigger('click')
    await flushPromises()

    expect(openSpy).toHaveBeenCalledWith('', '_blank')
    expect(ventanaFalsa.opener).toBeNull()
    expect(ventanaFalsa.location.href).toBe(checkoutUrl)
    expect(ventanaFalsa.close).not.toHaveBeenCalled()

    const linkRetomar = vista.findAll('a.boton').find((a) => a.text() === 'Retomar checkout')!
    expect(linkRetomar.attributes('href')).toBe(checkoutUrl)
    expect(linkRetomar.attributes('target')).toBe('_blank')
    expect(linkRetomar.attributes('rel')).toBe('noopener noreferrer')

    window.dispatchEvent(new Event('focus'))
    await flushPromises()

    expect(verificaciones).toBe(1)
    expect(vista.text()).toContain('Pago de prueba acreditado por Mercado Pago.')
    expect(vista.text()).toContain('El Presupuesto ya está pagado.')
    vista.unmount()
  } finally {
    openSpy.mockRestore()
  }
})

it('cierra la pestaña auxiliar si falla la creación de la orden en Mercado Pago', async () => {
  const ventanaFalsa = {
    opener: window as Window | null,
    closed: false,
    location: { href: '' },
    close: vi.fn(),
  }
  const openSpy = vi.spyOn(window, 'open').mockReturnValue(ventanaFalsa as unknown as Window)

  fetchFalso.mockImplementation(async (request) => {
    const req = request as Request
    const ruta = new URL(req.url).pathname
    if (ruta.endsWith('/mercadopago') && req.method === 'POST') {
      return respuesta(502, { message: 'Error al conectar con Mercado Pago' })
    }
    if (ruta.endsWith('/mercadopago')) {
      return respuesta(200, {
        estado: 'disponible',
        cotizacion_token: 'cotizacion-prueba',
        cotizacion: {
          monto_usd: '500.00', monto_ars: '750000.00', ars_por_usd: '1500.00', fuente: 'oficial', fecha: null,
        },
      })
    }
    if (ruta.endsWith('/cupones')) return respuesta(200, [])
    return respuesta(200, {
      estado: 'POR_PAGAR',
      presupuesto: {
        cantidad_genes: 1, monto_base_usd: '500.00', monto_a_pagar_usd: '500.00', modalidad: 'PARTICULAR',
      },
    })
  })

  try {
    const vista = mount(Pagar, { props: { id: '3' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    const botonMp = vista.findAll('button').find((b) => b.text().includes('con Mercado Pago'))!
    await botonMp.trigger('click')
    await flushPromises()

    expect(ventanaFalsa.close).toHaveBeenCalledTimes(1)
    expect(vista.text()).toContain('Error al conectar con Mercado Pago')
    vista.unmount()
  } finally {
    openSpy.mockRestore()
  }
})
