<script setup lang="ts">
/** Selector de varios valores para un filtro del tablero: popover con casillas (y buscador si hay muchas
 *  opciones). Vacío = sin filtrar. Emite la lista completa elegida cada vez que cambia. */
import { ChevronDown } from '@lucide/vue'
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui'
import { computed, ref } from 'vue'

const props = defineProps<{
  clave: string
  etiqueta: string
  todos: string // "Todas las patologías"
  plural: string // "patologías"
  items: { valor: string; texto: string }[]
  elegidos: string[]
}>()
const emit = defineEmits<{ cambiar: [valores: string[]] }>()

const busqueda = ref('')
const visibles = computed(() => {
  const q = busqueda.value.trim().toLocaleLowerCase('es')
  return q ? props.items.filter((i) => i.texto.toLocaleLowerCase('es').includes(q)) : props.items
})
const resumen = computed(() => {
  const n = props.elegidos.length
  if (n === 0) return props.todos
  if (n === 1) return props.items.find((i) => i.valor === props.elegidos[0])?.texto ?? props.elegidos[0]
  return `${n} ${props.plural}`
})

function alternar(valor: string): void {
  const actual = new Set(props.elegidos)
  if (actual.has(valor)) actual.delete(valor)
  else actual.add(valor)
  // Se mantiene el orden de las opciones (la URL queda estable).
  emit(
    'cambiar',
    props.items.map((i) => i.valor).filter((v) => actual.has(v)),
  )
}
</script>

<template>
  <div class="grid gap-1 text-xs font-medium">
    <span :id="`filtro-${clave}`" class="text-muted-foreground">{{ etiqueta }}</span>
    <PopoverRoot @update:open="(abierto: boolean) => !abierto && (busqueda = '')">
      <PopoverTrigger
        :aria-labelledby="`filtro-${clave}`"
        :data-filtro="clave"
        :class="[
          'border-input bg-card focus-visible:border-ring focus-visible:ring-ring/50 flex h-9 w-48 items-center justify-between gap-2 rounded-md border px-3 text-sm font-normal shadow-xs outline-none focus-visible:ring-3',
          elegidos.length ? 'text-foreground' : 'text-muted-foreground',
        ]"
      >
        <span class="truncate">{{ resumen }}</span>
        <ChevronDown class="size-4 shrink-0 opacity-50" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverPortal>
        <PopoverContent
          align="start"
          :side-offset="4"
          class="bg-popover text-popover-foreground z-50 grid w-64 gap-2 rounded-md border p-2 text-sm shadow-md"
        >
          <input
            v-if="items.length > 12"
            v-model="busqueda"
            type="search"
            :placeholder="`Buscar ${plural}…`"
            :aria-label="`Buscar ${plural}`"
            class="border-input bg-background h-8 rounded-md border px-2 text-sm outline-none"
          />
          <div class="grid max-h-64 overflow-auto" role="group" :aria-label="etiqueta">
            <label
              v-for="i in visibles"
              :key="i.valor"
              class="hover:bg-muted flex cursor-pointer items-center gap-2 rounded px-2 py-1.5"
            >
              <input
                type="checkbox"
                class="accent-primary size-4"
                :checked="elegidos.includes(i.valor)"
                :data-opcion="i.valor"
                @change="alternar(i.valor)"
              />
              <span class="truncate" :title="i.texto">{{ i.texto }}</span>
            </label>
            <p v-if="!visibles.length" class="text-muted-foreground px-2 py-1.5">Sin resultados.</p>
          </div>
          <button
            v-if="elegidos.length"
            type="button"
            class="text-primary justify-self-start px-2 text-xs font-medium underline-offset-4 hover:underline"
            @click="emit('cambiar', [])"
          >
            Quitar selección
          </button>
        </PopoverContent>
      </PopoverPortal>
    </PopoverRoot>
  </div>
</template>
