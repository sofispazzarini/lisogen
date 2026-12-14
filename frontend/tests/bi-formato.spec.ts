import { describe, expect, it } from 'vitest'
import { conNota, corto, dias, eje, entero, fechaCorte, fechaHora, notaParcial, pct, periodo, periodoCorto, usd, valorKpi } from '@/modules/bi/formato'

// Formato es-AR del tablero de BI: punto de miles y coma decimal.
describe('formato del tablero BI', () => {
  it('números, plata, días y porcentajes', () => {
    expect(entero(12345)).toBe('12.345')
    expect(usd(5898.6)).toBe('USD 5.899')
    expect(dias(54.2)).toBe('54,2 días')
    expect(pct(17.2)).toBe('17,2 %')
    expect(dias(null)).toBe('—')
  })

  it('fecha de corte y períodos', () => {
    expect(fechaCorte('2026-12-14')).toBe('14/12/2026')
    expect(fechaCorte('2026-12-14T03:00:00Z')).toBe('14/12/2026')
    expect(periodo('2026-03')).toBe('mar 2026')
    expect(periodo('2026-T3')).toBe('T3 2026')
    expect(periodo('2025')).toBe('2025')
    expect(periodoCorto('2026-03')).toBe('mar 26')
  })

  it('ejes sin decimales y etiquetas cortas', () => {
    expect(eje(dias)(8000)).toBe('8.000 días')
    expect(eje(pct)(10)).toBe('10 %')
    expect(corto('Obra Social del Personal de la Construcción', 20).length).toBeLessThanOrEqual(21)
  })

  it('valor de KPI según su unidad', () => {
    expect(valorKpi({ valor: 918.8, unidad: 'USD' })).toBe('USD 919')
    expect(valorKpi({ valor: 65, unidad: '%' })).toBe('65,0 %')
  })

  it('nota del mes parcial y fecha con hora', () => {
    const filas = [
      { mes: '2026-11', parcial: false },
      { mes: '2026-12', parcial: true },
    ]
    expect(notaParcial(filas, (f: { mes: string }) => f.mes, '2026-12-14')).toBe('Dic 2026 llega hasta el 14/12.')
    expect(notaParcial([{ mes: '2026-11', parcial: false }], (f: { mes: string }) => f.mes, '2026-12-14')).toBeNull()
    expect(conNota('Lectura.', null)).toBe('Lectura.')
    expect(conNota('Lectura.', 'Nota.')).toBe('Lectura. Nota.')
    expect(fechaHora('2026-12-14T22:00:00Z')).toBe('14/12/2026 19:00')
  })
})
