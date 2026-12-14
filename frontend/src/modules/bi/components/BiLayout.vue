<script setup lang="ts">
import '@/styles/bi.css'
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { TooltipProvider } from '@/components/ui/tooltip'
import { MENSAJES, corteActual, dwCaido, reintentar } from '../composables/useBi'
import { soloComunes } from '../composables/useFiltros'
import { fechaCorte } from '../formato'
import FiltrosBi from './FiltrosBi.vue'

const PESTANAS = [
  { nombre: 'bi-pulso', texto: 'Pulso' },
  { nombre: 'bi-cuellos', texto: 'Cuellos de botella' },
  { nombre: 'bi-plata', texto: 'Plata' },
  { nombre: 'bi-logistica', texto: 'Logística y calidad' },
  { nombre: 'bi-diagnostico', texto: 'Diagnóstico' },
  { nombre: 'bi-modelo', texto: 'Cómo está hecho' },
] as const

const route = useRoute()
const router = useRouter()
const actual = computed(() => String(route.name ?? 'bi-pulso'))
/** "Cómo está hecho" no se filtra: muestra la última carga completa del DW. */
const conFiltros = computed(() => route.name !== 'bi-modelo')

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
            <template v-if="dwCaido || !corteActual"><strong class="text-foreground">Sin datos</strong></template>
            <template v-else>
              Datos al <strong class="text-foreground">{{ fechaCorte(corteActual) }}</strong> · última corrida del ETL
            </template>
          </p>
        </div>
        <FiltrosBi v-if="conFiltros" />
      </header>
      <Tabs :model-value="actual" @update:model-value="ir">
        <TabsList class="h-10">
          <TabsTrigger v-for="p in PESTANAS" :key="p.nombre" :value="p.nombre" class="px-3" :data-pestana="p.nombre">
            {{ p.texto }}
          </TabsTrigger>
        </TabsList>
      </Tabs>
      <Alert v-if="dwCaido" variant="destructive" class="border-alerta/50 bg-alerta/5" data-dw-caido>
        <AlertTitle class="text-base">{{ MENSAJES.dw }}</AlertTitle>
        <AlertDescription class="flex flex-wrap items-center justify-between gap-3">
          <span>El tablero lee lisogen_dw: si no existe o no tiene una corrida del ETL, no hay nada para mostrar.</span>
          <button
            type="button"
            class="border-alerta/60 text-alerta hover:bg-alerta/10 rounded-md border px-3 py-1.5 text-sm font-semibold"
            data-reintentar
            @click="reintentar"
          >
            Reintentar
          </button>
        </AlertDescription>
      </Alert>
      <!-- Con el DW caído la página queda montada (para reintentar) pero oculta: ni KPIs ni gráficos. -->
      <div v-show="!dwCaido">
        <RouterView />
      </div>
    </div>
  </TooltipProvider>
</template>
