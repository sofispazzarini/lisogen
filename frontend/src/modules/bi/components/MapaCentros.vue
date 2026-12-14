<script setup lang="ts">
/** Mapa de los Centros de Extracción (mismo patrón que src/components/MapaLeaflet.vue): un círculo por Centro,
 *  radio según los estudios y color según la tasa de reextracción. Popups armados con nodos de texto. */
import 'leaflet/dist/leaflet.css'
import L from 'leaflet'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ESCALA_MAPA } from '../colores'
import { entero, pct } from '../formato'

export interface CentroMapa {
  centro: string
  provincia: string
  lat: number
  lng: number
  estudios: number
  reextracciones: number
  tasa: number | null
}

const props = defineProps<{ centros: CentroMapa[] }>()

const contenedor = ref<HTMLElement | null>(null)
let mapa: L.Map | null = null
let capa: L.LayerGroup | null = null

function color(t: number | null): string {
  if (t === null) return ESCALA_MAPA[0]!
  if (t >= 12) return ESCALA_MAPA[3]!
  if (t >= 7) return ESCALA_MAPA[2]!
  if (t >= 3) return ESCALA_MAPA[1]!
  return ESCALA_MAPA[0]!
}

function popup(c: CentroMapa): HTMLElement {
  const div = document.createElement('div')
  const t = document.createElement('strong')
  t.textContent = c.centro
  div.append(
    t,
    document.createElement('br'),
    document.createTextNode(c.provincia),
    document.createElement('br'),
    document.createTextNode(
      `${entero(c.estudios)} estudios · ${entero(c.reextracciones)} reextracciones (${pct(c.tasa)})`,
    ),
  )
  return div
}

function pintar(): void {
  if (!mapa || !capa) return
  capa.clearLayers()
  const max = Math.max(1, ...props.centros.map((c) => c.estudios))
  for (const c of props.centros) {
    const fill = color(c.tasa)
    const punto = L.circleMarker([c.lat, c.lng], {
      radius: 6 + 18 * Math.sqrt(c.estudios / max),
      color: '#ffffff',
      weight: 1.5,
      fillColor: fill,
      fillOpacity: 0.85,
    })
    punto.bindTooltip(c.centro).bindPopup(popup(c))
    capa.addLayer(punto)
  }
  if (props.centros.length > 1) {
    mapa.fitBounds(L.latLngBounds(props.centros.map((c) => [c.lat, c.lng] as [number, number])), { padding: [24, 24] })
  }
}

onMounted(() => {
  if (!contenedor.value) return
  mapa = L.map(contenedor.value, { scrollWheelZoom: false }).setView([-38.4, -63.6], 4)
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 18,
    attribution: '&copy; OpenStreetMap',
  }).addTo(mapa)
  capa = L.layerGroup().addTo(mapa)
  pintar()
})

watch(() => props.centros, pintar, { deep: true })
onBeforeUnmount(() => mapa?.remove())
</script>

<template>
  <div class="grid gap-2">
    <div ref="contenedor" class="h-80 w-full overflow-hidden rounded-lg border" role="region" aria-label="Mapa de Centros de Extracción"></div>
    <div class="text-muted-foreground flex flex-wrap items-center gap-3 text-xs">
      <span>Tasa de reextracción:</span>
      <span v-for="(c, i) in ['menos de 3 %', '3 a 7 %', '7 a 12 %', '12 % o más']" :key="c" class="inline-flex items-center gap-1">
        <span class="ring-foreground/40 inline-block size-3 rounded-full ring-1" :style="{ background: ESCALA_MAPA[i] }"></span>{{ c }}
      </span>
      <span>· Radio: cantidad de estudios</span>
    </div>
  </div>
</template>
