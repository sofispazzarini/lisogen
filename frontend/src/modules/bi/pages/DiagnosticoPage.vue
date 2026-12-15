<script setup lang="ts">
import { computed } from 'vue'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { biApi } from '../api'
import { INTERNO } from '../colores'
import GraficoBarras from '../components/GraficoBarras.vue'
import GraficoCard from '../components/GraficoCard.vue'
import ComparacionSospecha from '../components/ComparacionSospecha.vue'
import DonaCategorias from '../components/DonaCategorias.vue'
import KpiCard from '../components/KpiCard.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { entero, pct } from '../formato'

const { comunes, opcion, poner } = useFiltros()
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
  if (typeof valor === 'string' && valor) poner({ [clave]: valor === porDefecto ? undefined : valor })
}

const lecturaPositividad = computed(() => {
  const top = positividad.value[0]
  return top ? `${top.etiqueta} tiene la positividad más alta: ${pct(top.tasa)} (${entero(top.positivos)} de ${entero(top.finalizados)}).` : null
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
  return top ? `${top.etiqueta} deriva más estudios (${entero(top.estudios)}).` : null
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
      <GraficoCard titulo="Positividad" :lectura="lecturaPositividad" :cargando="cargando" :error="mensajeError" :vacio="vacia(positividad)">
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
        <DonaCategorias
          v-if="positividad.length <= 5"
          :filas="positividad"
          :valor="(d) => d.positivos"
          :etiqueta="(d) => d.etiqueta"
          :detalle="(d) => `Positividad ${pct(d.tasa)} · ${entero(d.positivos)} de ${entero(d.finalizados)} finalizados`"
          unidad="positivos"
        />
        <GraficoBarras
          v-else
          :filas="positividad"
          :etiqueta="(d) => d.etiqueta"
          :series="[{ clave: 'tasa', nombre: 'Positividad', color: INTERNO }]"
          :extras="[{ clave: 'positivos', nombre: 'Positivos', valor: (d) => `${entero(d.positivos)} de ${entero(d.finalizados)}` }]"
          :formato="pct"
          horizontal
        />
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
          :series="[{ clave: 'estudios', nombre: 'Estudios', color: INTERNO }]"
          :formato="entero"
          horizontal
        />
      </GraficoCard>
    </div>
  </section>
</template>
