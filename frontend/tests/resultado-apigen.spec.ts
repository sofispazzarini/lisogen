import { mount } from '@vue/test-utils'
import { expect, test } from 'vitest'
import type { Esquemas } from '@/api/cliente'
import ResultadoVista from '@/components/ResultadoVista.vue'

const historico: Esquemas['ResultadoSalida'] = {
  formato: 'HISTORICO',
  tipo: 'POSITIVO',
  confirmado_at: '2026-12-08T12:00:00Z',
  pdf_url: '/historico.pdf',
  variantes: [],
}

test('conserva la conclusión y la descarga de un informe histórico', () => {
  const vista = mount(ResultadoVista, { props: { resultado: historico } })
  expect(vista.text()).toContain('Positivo')
  expect(vista.get('a').attributes('href')).toBe('/historico.pdf')
})

test('muestra todas las patologías no evaluables con su motivo', () => {
  const vista = mount(ResultadoVista, {
    props: {
      resultado: {
        ...historico,
        tipo: null,
        formato: 'POR_PATOLOGIA',
        patologias: [
          { nombre: 'Fabry', resultado: 'NO_EVALUABLE', motivo: 'Sin genes evaluables.' },
          { nombre: 'Pompe', resultado: 'NO_EVALUABLE', motivo: 'Faltan datos de copias.' },
        ],
      },
    },
  })
  expect(vista.text()).toContain('No se pudo evaluar ninguna de las patologías')
  expect(vista.text()).toContain('Fabry')
  expect(vista.text()).toContain('Sin genes evaluables.')
  expect(vista.text()).toContain('Pompe')
  expect(vista.text()).toContain('Faltan datos de copias.')
  expect(vista.find('.tipo').exists()).toBe(false)
})
