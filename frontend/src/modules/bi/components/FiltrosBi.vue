<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { reintentos } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'

const TODOS = 'todos'
const { comunes, hayFiltros, poner, limpiar, opciones, cargarOpciones } = useFiltros()

function traerOpciones(): void {
  cargarOpciones().catch(() => undefined) // si el DW no responde, BiLayout muestra el aviso
}
onMounted(traerOpciones)
watch(reintentos, traerOpciones)

const selectores = computed(() => [
  {
    clave: 'anio',
    etiqueta: 'Año',
    todos: 'Todos los años',
    valor: comunes.value.anio,
    items: (opciones.value?.anios ?? []).map((a) => ({ valor: String(a), texto: String(a) })),
  },
  {
    clave: 'patologia_key',
    etiqueta: 'Patología',
    todos: 'Todas las patologías',
    valor: comunes.value.patologia_key,
    items: (opciones.value?.patologias ?? []).map((p) => ({ valor: String(p.key), texto: p.etiqueta })),
  },
  {
    clave: 'obra_social_key',
    etiqueta: 'Obra Social',
    todos: 'Todas las coberturas',
    valor: comunes.value.obra_social_key,
    items: (opciones.value?.obras_sociales ?? []).map((o) => ({ valor: String(o.key), texto: o.obra_social_completo })),
  },
])

function cambiar(clave: string, v: unknown): void {
  poner({ [clave]: v === TODOS || v === null || v === undefined ? undefined : String(v) })
}
</script>

<template>
  <div class="flex flex-wrap items-end gap-3" role="group" aria-label="Filtros del tablero">
    <label v-for="s in selectores" :key="s.clave" class="grid gap-1 text-xs font-medium">
      <span class="text-muted-foreground">{{ s.etiqueta }}</span>
      <Select :model-value="s.valor === undefined ? TODOS : String(s.valor)" @update:model-value="cambiar(s.clave, $event)">
        <SelectTrigger class="bg-card h-9 w-56 text-sm" :data-filtro="s.clave">
          <SelectValue :placeholder="s.todos" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem :value="TODOS">{{ s.todos }}</SelectItem>
          <SelectItem v-for="i in s.items" :key="i.valor" :value="i.valor">{{ i.texto }}</SelectItem>
        </SelectContent>
      </Select>
    </label>
    <button
      v-if="hayFiltros"
      type="button"
      class="text-primary h-9 px-2 text-sm font-medium underline-offset-4 hover:underline"
      @click="limpiar"
    >
      Limpiar
    </button>
  </div>
</template>
