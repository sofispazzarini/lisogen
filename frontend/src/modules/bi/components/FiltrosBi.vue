<script setup lang="ts">
/** Filtros comunes del tablero. Cada uno acepta varios valores (se suman dentro del filtro y se cruzan entre
 *  filtros); viven repetidos en la query string (`?anio=2025&anio=2026`). */
import { computed, onMounted, watch } from 'vue'
import { reintentos } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import FiltroMultiple from './FiltroMultiple.vue'

const { textos, hayFiltros, poner, limpiar, opciones, cargarOpciones } = useFiltros()

function traerOpciones(): void {
  cargarOpciones().catch(() => undefined) // si el DW no responde, BiLayout muestra el aviso
}
onMounted(traerOpciones)
watch(reintentos, traerOpciones)

const grupos = computed(() => textos('grupo'))

const selectores = computed(() => [
  {
    clave: 'anio',
    etiqueta: 'Año',
    todos: 'Todos los años',
    plural: 'años',
    items: (opciones.value?.anios ?? []).map((a) => ({ valor: String(a), texto: String(a) })),
  },
  {
    clave: 'mes',
    etiqueta: 'Mes',
    todos: 'Todos los meses',
    plural: 'meses',
    items: (opciones.value?.meses ?? []).map((m) => ({ valor: String(m.key), texto: m.etiqueta })),
  },
  {
    clave: 'grupo',
    etiqueta: 'Grupo',
    todos: 'Todos los grupos',
    plural: 'grupos',
    items: (opciones.value?.grupos ?? []).map((g) => ({ valor: g, texto: g })),
  },
  {
    clave: 'patologia_key',
    etiqueta: 'Patología',
    todos: 'Todas las patologías',
    plural: 'patologías',
    // Con grupos elegidos, sólo las patologías de esos grupos.
    items: (opciones.value?.patologias ?? [])
      .filter((p) => !grupos.value.length || grupos.value.includes(p.grupo))
      .map((p) => ({ valor: String(p.key), texto: p.etiqueta })),
  },
  {
    clave: 'obra_social_key',
    etiqueta: 'Obra Social',
    todos: 'Todas las coberturas',
    plural: 'coberturas',
    items: (opciones.value?.obras_sociales ?? []).map((o) => ({ valor: String(o.key), texto: o.obra_social_completo })),
  },
])
</script>

<template>
  <div class="flex flex-wrap items-end gap-3" role="group" aria-label="Filtros del tablero">
    <FiltroMultiple
      v-for="s in selectores"
      :key="s.clave"
      :clave="s.clave"
      :etiqueta="s.etiqueta"
      :todos="s.todos"
      :plural="s.plural"
      :items="s.items"
      :elegidos="textos(s.clave)"
      @cambiar="(v) => poner({ [s.clave]: v })"
    />
    <!-- Siempre ocupa su lugar (invisible sin filtros): así los selectores no se corren al elegir. -->
    <button
      type="button"
      :class="['text-primary h-9 px-2 text-sm font-medium underline-offset-4 hover:underline', !hayFiltros && 'invisible']"
      :aria-hidden="!hayFiltros"
      :tabindex="hayFiltros ? 0 : -1"
      @click="limpiar"
    >
      Limpiar
    </button>
  </div>
</template>
