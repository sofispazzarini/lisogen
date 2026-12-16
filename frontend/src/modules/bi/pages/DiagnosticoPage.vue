<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { Badge } from '@/components/ui/badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { biApi } from '../api'
import { INTERNO } from '../colores'
import BarraDrill from '../components/BarraDrill.vue'
import GraficoBarras from '../components/GraficoBarras.vue'
import GraficoCard from '../components/GraficoCard.vue'
import ComparacionSospecha from '../components/ComparacionSospecha.vue'
import DonaCategorias from '../components/DonaCategorias.vue'
import KpiCard from '../components/KpiCard.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { MENSAJES, tipoError } from '../composables/useBi'
import { entero, fechaCorte, pct } from '../formato'
import type { FilaEstudioPositividad } from '../tipos'

const { comunes, opcion, texto, poner } = useFiltros()
const nivelPatologia = computed(() => opcion('nivel_patologia', ['grupo', 'patologia'] as const, 'grupo'))
const nivelMedico = computed(() => opcion('nivel_medico', ['especialidad', 'medico'] as const, 'especialidad'))

const { datos, cargando, mensajeError } = useBi(
  () => ({ ...comunes.value, nivel_patologia: nivelPatologia.value, nivel_medico: nivelMedico.value }),
  biApi.diagnostico,
)
const kpis = computed(() => datos.value?.kpis ?? [])
const series = computed(() => datos.value?.series)

const positividad = computed(() => series.value?.positividad ?? []) // de mayor a menor tasa
const porSospecha = computed(() => [...(series.value?.por_sospecha ?? [])].sort((a, b) => (b.tasa ?? 0) - (a.tasa ?? 0)))
const derivaciones = computed(() => series.value?.derivaciones ?? []) // de mayor a menor

function cambiar(clave: string, valor: unknown, porDefecto: string): void {
  if (typeof valor !== 'string' || !valor) return
  // Al cambiar Grupo/Patología, la selección del drill-down deja de tener sentido.
  const extra = clave === 'nivel_patologia' ? { positividad: undefined } : {}
  poner({ [clave]: valor === porDefecto ? undefined : valor, ...extra })
}

/* ---- Drill-down de Positividad: los Estudios del grupo o la patología elegida (query param `positividad`) */
const seleccion = computed(() => texto('positividad'))
const filaSeleccion = computed(() => positividad.value.find((f) => f.etiqueta === seleccion.value))
const estudios = shallowRef<FilaEstudioPositividad[]>([])
const cargandoEstudios = ref(false)
const errorEstudios = ref<string | null>(null)
let pedido = 0
watch(
  () => JSON.stringify([seleccion.value, nivelPatologia.value, comunes.value]),
  async () => {
    const valor = seleccion.value
    const id = ++pedido
    estudios.value = []
    errorEstudios.value = null
    if (!valor) return
    cargandoEstudios.value = true
    try {
      const r = await biApi.estudiosPositividad({ ...comunes.value, nivel_patologia: nivelPatologia.value, valor })
      if (id === pedido) estudios.value = r.estudios
    } catch (e) {
      if (id === pedido) errorEstudios.value = MENSAJES[tipoError(e)]
    } finally {
      if (id === pedido) cargandoEstudios.value = false
    }
  },
  { immediate: true },
)
function verEstudios(etiqueta: string): void {
  poner({ positividad: etiqueta })
}
function volver(): void {
  poner({ positividad: undefined })
}
const migasPositividad = computed(() => [
  nivelPatologia.value === 'grupo' ? 'Todos los grupos' : 'Todas las patologías',
  ...(seleccion.value ? [seleccion.value] : []),
])
const opcionesPositividad = computed(() =>
  seleccion.value ? [] : positividad.value.map((f) => ({ texto: f.etiqueta, valor: f.etiqueta })),
)
const positividadGlobal = computed(() => {
  const v = kpis.value.find((k) => k.id === 'positividad')?.valor
  return typeof v === 'number' ? v : null
})

const lecturaPositividad = computed(() => {
  const top = positividad.value[0]
  const f = filaSeleccion.value
  if (f) return `${f.etiqueta}: ${pct(f.tasa)} de positividad (${entero(f.positivos)} de ${entero(f.finalizados)} estudios finalizados).`
  return top
    ? `${top.etiqueta} tiene la positividad más alta: ${pct(top.tasa)} (${entero(top.positivos)} de ${entero(top.finalizados)}). Tocá un ${nivelPatologia.value === 'grupo' ? 'grupo' : 'patología'} para ver sus estudios.`
    : null
})
/** La razón la calcula la API (KPI razon_familiar_clinica); no se muestra en la fila de KPIs. */
const razon = computed(() => {
  const v = kpis.value.find((k) => k.id === 'razon_familiar_clinica')?.valor
  return typeof v === 'number' ? v : null
})
const kpisVisibles = computed(() => kpis.value.filter((k) => k.id !== 'razon_familiar_clinica'))
const lecturaSospecha = computed(() =>
  razon.value !== null ? `Positividad de los estudios finalizados según por qué se pidió el estudio.` : null,
)
const lecturaDerivaciones = computed(() => {
  const top = derivaciones.value[0]
  return top ? `${top.etiqueta} deriva el ${pct(top.pct)} de los estudios (${entero(top.estudios)} de ${entero(top.total)}).` : null
})
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-diagnostico">
    <div>
      <h1 id="titulo-diagnostico">¿Qué encuentra el laboratorio?</h1>
      <p class="text-muted-foreground">Positividad por patología y por tipo de sospecha, y quién deriva los estudios.</p>
    </div>
    <div class="grid gap-4 sm:grid-cols-3">
      <KpiCard v-for="k in kpisVisibles" :key="k.id" :kpi="k" />
    </div>
    <div class="grid gap-4 lg:grid-cols-2">
      <GraficoCard titulo="Positividad" :lectura="lecturaPositividad" :cargando="cargando" :error="mensajeError" :vacio="vacia(positividad)" :ancho="!!seleccion">
        <template #acciones>
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            class="mt-2 justify-start"
            :model-value="nivelPatologia"
            aria-label="Nivel de patología"
            @update:model-value="cambiar('nivel_patologia', $event, 'grupo')"
          >
            <ToggleGroupItem value="grupo" data-nivel="grupo">Grupo</ToggleGroupItem>
            <ToggleGroupItem value="patologia" data-nivel="patologia">Patología</ToggleGroupItem>
          </ToggleGroup>
        </template>
        <BarraDrill :migas="migasPositividad" :opciones="opcionesPositividad" texto-bajar="Ver los estudios de:" @subir="volver" @bajar="verEstudios">
          <template v-if="!seleccion">
            <DonaCategorias
              v-if="positividad.length <= 5"
              :filas="positividad"
              :valor="(d) => d.positivos"
              :etiqueta="(d) => d.etiqueta"
              :principal="(d) => `${pct(d.tasa)} positivo`"
              :detalle="(d) => `${entero(d.positivos)} de ${entero(d.finalizados)} finalizados`"
              :centro="{ valor: pct(positividadGlobal), rotulo: 'positividad' }"
              unidad="positivos"
              clicable
              @seleccionar="(d) => verEstudios(d.etiqueta)"
            />
            <GraficoBarras
              v-else
              :filas="positividad"
              :etiqueta="(d) => d.etiqueta"
              :series="[{ clave: 'tasa', nombre: 'Positividad', color: INTERNO }]"
              :extras="[{ clave: 'positivos', nombre: 'Positivos', valor: (d) => `${entero(d.positivos)} de ${entero(d.finalizados)}` }]"
              :formato="pct"
              clicable
              horizontal
              @seleccionar="(d) => verEstudios(String(d.etiqueta))"
            />
          </template>
          <div v-else class="grid gap-2" data-drill-positividad>
            <p v-if="cargandoEstudios" class="text-muted-foreground text-sm">Cargando estudios…</p>
            <p v-else-if="errorEstudios" class="text-muted-foreground text-sm" role="alert">{{ errorEstudios }}</p>
            <p v-else-if="!estudios.length" class="text-muted-foreground text-sm">No hay estudios finalizados para esta selección.</p>
            <div v-else class="max-h-96 overflow-auto rounded-md border">
              <Table>
                <TableHeader class="bg-card sticky top-0">
                  <TableRow>
                    <TableHead>Estudio</TableHead>
                    <TableHead v-if="nivelPatologia === 'grupo'">Patología</TableHead>
                    <TableHead>Resultado</TableHead>
                    <TableHead>Médico</TableHead>
                    <TableHead>Obra Social</TableHead>
                    <TableHead class="text-right">Resultado el</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="e in estudios" :key="e.codigo_estudio">
                    <TableCell class="font-mono text-xs">{{ e.codigo_estudio }}</TableCell>
                    <TableCell v-if="nivelPatologia === 'grupo'">{{ e.patologia }}</TableCell>
                    <TableCell>
                      <span class="flex gap-1 whitespace-nowrap">
                        <Badge :variant="e.positivo ? 'default' : 'secondary'">{{ e.positivo ? 'Positivo' : 'Negativo' }}</Badge>
                        <Badge v-if="e.tiene_vus" variant="outline">VUS</Badge>
                      </span>
                    </TableCell>
                    <TableCell>{{ e.medico }}</TableCell>
                    <TableCell>{{ e.obra_social }}</TableCell>
                    <TableCell class="text-right tabular-nums">{{ fechaCorte(e.fecha_resultado) }}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
            <p v-if="estudios.length === 500" class="text-muted-foreground text-xs">Se muestran los primeros 500.</p>
          </div>
        </BarraDrill>
      </GraficoCard>
      <GraficoCard
        titulo="Sospecha familiar contra clínica"
        :lectura="lecturaSospecha"
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(porSospecha)"
      >
        <ComparacionSospecha :filas="porSospecha" :razon="razon" />
      </GraficoCard>
      <GraficoCard titulo="Derivaciones" :lectura="lecturaDerivaciones" :cargando="cargando" :error="mensajeError" :vacio="vacia(derivaciones)" ancho>
        <template #acciones>
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            class="mt-2 justify-start"
            :model-value="nivelMedico"
            aria-label="Nivel de médico"
            @update:model-value="cambiar('nivel_medico', $event, 'especialidad')"
          >
            <ToggleGroupItem value="especialidad" data-nivel="especialidad">Especialidad</ToggleGroupItem>
            <ToggleGroupItem value="medico" data-nivel="medico">Médico</ToggleGroupItem>
          </ToggleGroup>
        </template>
        <GraficoBarras
          :filas="derivaciones"
          :etiqueta="(d) => d.etiqueta"
          :series="[{ clave: 'pct', nombre: 'De los estudios', color: INTERNO }]"
          :extras="[{ clave: 'estudios', nombre: 'Estudios', valor: (d) => `${entero(d.estudios)} de ${entero(d.total)}` }]"
          :formato="pct"
          horizontal
        />
      </GraficoCard>
    </div>
  </section>
</template>
