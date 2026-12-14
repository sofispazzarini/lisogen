<script setup lang="ts">
import '@/styles/bi.css'
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { TooltipProvider } from '@/components/ui/tooltip'
import { corteActual } from '../composables/useBi'
import { soloComunes } from '../composables/useFiltros'
import { fechaCorte } from '../formato'
import FiltrosBi from './FiltrosBi.vue'

const PESTANAS = [
  { nombre: 'bi-pulso', texto: 'Pulso' },
  { nombre: 'bi-cuellos', texto: 'Cuellos de botella' },
  { nombre: 'bi-plata', texto: 'Plata' },
  { nombre: 'bi-logistica', texto: 'Logística y calidad' },
  { nombre: 'bi-diagnostico', texto: 'Diagnóstico' },
] as const

const route = useRoute()
const router = useRouter()
const actual = computed(() => String(route.name ?? 'bi-pulso'))

/** Al cambiar de pestaña se conservan los filtros comunes; el drill es propio de cada página. */
function ir(nombre: string | number): void {
  void router.push({ name: String(nombre), query: soloComunes(route.query) })
}
</script>

<template>
  <TooltipProvider>
    <div class="bi-raiz text-foreground grid gap-6">
      <header class="flex flex-wrap items-end justify-between gap-4">
        <div class="grid gap-1">
          <p class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Tablero del Gerente Médico</p>
          <p class="text-muted-foreground text-sm" data-corte>
            Datos al <strong class="text-foreground">{{ fechaCorte(corteActual) }}</strong> · última corrida del ETL
          </p>
        </div>
        <FiltrosBi />
      </header>
      <Tabs :model-value="actual" @update:model-value="ir">
        <TabsList class="h-10">
          <TabsTrigger v-for="p in PESTANAS" :key="p.nombre" :value="p.nombre" class="px-3" :data-pestana="p.nombre">
            {{ p.texto }}
          </TabsTrigger>
        </TabsList>
      </Tabs>
      <RouterView />
    </div>
  </TooltipProvider>
</template>
