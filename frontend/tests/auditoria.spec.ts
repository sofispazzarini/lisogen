import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { Esquemas } from '@/api/cliente'
import ListaEventos from '@/components/ListaEventos.vue'
import { GRUPOS } from '@/layouts/navegacion'
import { routes } from '@/router'

function evento(cambios: Partial<Esquemas['EventoAuditoria']> = {}): Esquemas['EventoAuditoria'] {
  return {
    clave: 'auditoria-1',
    fecha: '2026-11-27T15:30:00Z',
    entidad: 'PACIENTE',
    entidad_id: 1,
    referencia: 'Juana Pérez · FAM-000001',
    accion: 'EDITAR_PACIENTE',
    descripcion: 'Modificó datos del Paciente: teléfono',
    cambios: [{ campo: 'telefono', etiqueta: 'Teléfono', antes: '1145550001', despues: '1166667777' }],
    usuario: 'Lucía Ferreyra (Médico Tratante)',
    es_consulta: false,
    ...cambios,
  }
}

describe('ListaEventos', () => {
  it('muestra qué cambió, el valor anterior y el nuevo, quién y cuándo', () => {
    const w = mount(ListaEventos, { props: { eventos: [evento()] } })
    expect(w.text()).toContain('Modificó datos del Paciente: teléfono')
    expect(w.find('del').text()).toBe('1145550001')
    expect(w.find('ins').text()).toBe('1166667777')
    expect(w.text()).toContain('27/11/2026, 12:30 · Lucía Ferreyra (Médico Tratante)')
  })

  it('marca el valor vacío y muestra el motivo de un cambio de estado', () => {
    const w = mount(ListaEventos, {
      props: {
        eventos: [
          evento({ cambios: [{ campo: 'nro_afiliado', etiqueta: 'N.º de afiliado', antes: null, despues: 'A-1' }] }),
          evento({ clave: 'muestra-2', entidad: 'MUESTRA', descripcion: 'En Lote → En viaje a Corea', cambios: [], motivo: 'FedEx retiró el Lote', usuario: 'Sistema' }),
        ],
      },
    })
    expect(w.find('del').text()).toBe('(vacío)')
    expect(w.text()).toContain('FedEx retiró el Lote')
  })

  it('sin eventos muestra el texto de vacío', () => {
    expect(mount(ListaEventos, { props: { eventos: [], vacio: 'Nada todavía.' } }).text()).toBe('Nada todavía.')
  })
})

describe('Auditoría en la navegación', () => {
  it('todos los roles tienen la sección y su ruta existe', () => {
    const rutas = new Set(
      routes.flatMap((r) => (r.children ?? []).map((h) => `${r.path}${h.path ? `/${h.path}` : ''}`)),
    )
    for (const [rol, grupos] of Object.entries(GRUPOS)) {
      const auditoria = grupos.flatMap((g) => g.items).find((i) => i.ruta.endsWith('/auditoria'))
      expect(auditoria, rol).toBeDefined()
      expect(rutas.has(auditoria!.ruta), auditoria!.ruta).toBe(true)
    }
  })
})
