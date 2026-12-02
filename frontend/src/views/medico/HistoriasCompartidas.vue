<script setup lang="ts">
import { api, ok } from '@/api/cliente'
import Estado from '@/components/Estado.vue'
import { usarCarga } from '@/utils/composables'
import { fecha } from '@/utils/formato'

const { datos, cargando, error } = usarCarga(() => ok(api.GET('/medico/historias-compartidas')))
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>Historias compartidas</h1>
        <p>Pacientes que te dieron acceso para leer su historia clínica. Es sólo lectura y vale hasta que lo quiten.</p>
      </div>
    </div>
    <div class="tarjeta">
      <Estado :cargando="cargando" :error="error">
        <div class="tabla-contenedor">
          <table v-if="datos?.length" class="tabla tabla--apilable">
            <thead><tr><th>Paciente</th><th>Nacimiento</th><th>Acceso desde</th></tr></thead>
            <tbody>
              <tr v-for="h in datos" :key="h.paciente_id">
                <td><RouterLink :to="`/medico/historias-compartidas/${h.paciente_id}`">{{ h.paciente }}</RouterLink></td>
                <td data-etiqueta="Nacimiento">{{ fecha(h.fecha_nacimiento) }}</td>
                <td data-etiqueta="Acceso desde">{{ fecha(h.otorgado_at) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="vacio">Ningún Paciente te compartió su historia clínica.</p>
        </div>
      </Estado>
    </div>
  </section>
</template>