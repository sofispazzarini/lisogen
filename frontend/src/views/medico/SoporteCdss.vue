<script setup lang="ts">
import { ref } from 'vue'
import { api, ok, type Esquemas } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import BuscadorSnomed from '@/components/BuscadorSnomed.vue'
import CatalogoCdss from '@/components/CatalogoCdss.vue'
import Estado from '@/components/Estado.vue'
import PanelCdss from '@/components/PanelCdss.vue'
import { usarCdssAutomatico } from '@/utils/cdss'
import { usarCarga } from '@/utils/composables'

const sintomas = ref<Esquemas['Concepto'][]>([])
const cdss = usarCdssAutomatico(sintomas)

const catalogoAbierto = ref(false)
const { datos: catalogo, cargando: cargandoCatalogo, error: errorCatalogo, recargar: cargarCatalogo } = usarCarga(
  () => ok(api.GET('/medico/cdss/patologias')),
  false,
)

function alAlternarCatalogo(ev: Event): void {
  const abierto = (ev.target as HTMLDetailsElement).open
  catalogoAbierto.value = abierto
  if (abierto && !catalogo.value && !cargandoCatalogo.value) {
    void cargarCatalogo()
  }
}
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>Soporte CDSS</h1>
        <p>
          Consultá sugerencias diagnósticas a partir de síntomas SNOMED CT. Es una herramienta de apoyo: no
          reemplaza tu criterio ni constituye un diagnóstico confirmado.
        </p>
      </div>
      <button v-if="sintomas.length" class="boton" type="button" @click="sintomas = []">Limpiar síntomas</button>
    </div>

    <div class="tarjeta formulario">
      <BuscadorSnomed v-model="sintomas" />
      <Alerta v-if="!sintomas.length" tipo="info">
        Escribí al menos 3 letras para buscar síntomas SNOMED CT. Al agregarlos o quitarlos, la sugerencia del
        CDSS se actualiza automáticamente.
      </Alerta>
      <PanelCdss
        :resultado="cdss.resultado.value"
        :cargando="cdss.cargando.value"
        :error="cdss.error.value"
        @reintentar="cdss.reintentar"
      />
    </div>

    <details class="tarjeta" @toggle="alAlternarCatalogo">
      <summary class="cdss-resumen">Ver catálogo de referencia del CDSS (5 patologías lisosomales)</summary>
      <div v-if="catalogoAbierto" style="margin-top: 14px">
        <Estado :cargando="cargandoCatalogo" :error="errorCatalogo">
          <CatalogoCdss v-if="catalogo" :patologias="catalogo" />
        </Estado>
      </div>
    </details>
  </section>
</template>

<style scoped>
.cdss-resumen {
  cursor: pointer;
  font-weight: 600;
}
</style>
