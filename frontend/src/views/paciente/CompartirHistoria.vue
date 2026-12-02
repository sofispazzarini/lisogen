<script setup lang="ts">
import { ref } from 'vue'
import { api, ok } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import Estado from '@/components/Estado.vue'
import { usarAccion, usarCarga } from '@/utils/composables'
import { fecha } from '@/utils/formato'

const busqueda = ref('')
const { datos: accesos, cargando: cargandoAccesos, error: errorAccesos, recargar: recargarAccesos } = usarCarga(() =>
  ok(api.GET('/paciente/accesos')),
)
const { datos: medicos, cargando: cargandoMedicos, error: errorMedicos, recargar: recargarMedicos } = usarCarga(() =>
  ok(api.GET('/paciente/medicos', { params: { query: { q: busqueda.value.trim() || undefined } } })),
)
const { enCurso, error, exito, ejecutar } = usarAccion()

async function refrescar(): Promise<void> {
  await Promise.all([recargarAccesos(), recargarMedicos()])
}

/** S43: el Médico elegido puede leer el resumen de tu historia clínica y tus síntomas hasta que se lo quites. */
async function darAcceso(medicoId: number, nombre: string): Promise<void> {
  const r = await ejecutar(
    () => ok(api.POST('/paciente/accesos', { body: { medico_id: medicoId } })),
    `${nombre} ya puede ver tu historia clínica.`,
  )
  if (r) await refrescar()
}

async function quitarAcceso(accesoId: number, nombre: string): Promise<void> {
  const r = await ejecutar(
    () => ok(api.DELETE('/paciente/accesos/{acceso_id}', { params: { path: { acceso_id: accesoId } } })),
    `${nombre} ya no puede ver tu historia clínica.`,
  )
  if (r) await refrescar()
}
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>Compartir mi historia clínica</h1>
        <p>
          Elegí a qué Médicos dejás ver el resumen de tu historia clínica y tus síntomas. Sólo pueden leerla, y
          podés quitarles el acceso cuando quieras.
        </p>
      </div>
    </div>

    <Alerta v-if="error" tipo="error">{{ error }}</Alerta>
    <Alerta v-if="exito" tipo="exito">{{ exito }}</Alerta>

    <div class="tarjeta">
      <h2>Médicos con acceso</h2>
      <Estado :cargando="cargandoAccesos" :error="errorAccesos">
        <div class="tabla-contenedor">
          <table v-if="accesos?.length" class="tabla tabla--apilable">
            <thead><tr><th>Médico</th><th>Matrícula</th><th>Desde</th><th></th></tr></thead>
            <tbody>
              <tr v-for="a in accesos" :key="a.id">
                <td>{{ a.medico }}</td>
                <td data-etiqueta="Matrícula">{{ a.matricula }}</td>
                <td data-etiqueta="Desde">{{ fecha(a.otorgado_at) }}</td>
                <td>
                  <button class="boton boton--chico" type="button" :disabled="enCurso" @click="quitarAcceso(a.id, a.medico)">
                    Quitar acceso
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <p v-else class="vacio">Todavía no le diste acceso a ningún Médico.</p>
        </div>
      </Estado>
    </div>

    <div class="tarjeta pagina">
      <h2>Dar acceso a otro Médico</h2>
      <form class="fila" @submit.prevent="recargarMedicos">
        <input v-model="busqueda" type="search" placeholder="Buscar por nombre, apellido o matrícula" aria-label="Buscar Médico" style="flex: 1" />
        <button class="boton" type="submit">Buscar</button>
      </form>
      <Estado :cargando="cargandoMedicos" :error="errorMedicos">
        <div class="tabla-contenedor">
          <table v-if="medicos?.length" class="tabla tabla--apilable">
            <thead><tr><th>Médico</th><th>Matrícula</th><th>Especialidades</th><th></th></tr></thead>
            <tbody>
              <tr v-for="m in medicos" :key="m.id">
                <td>{{ m.nombre_completo }}</td>
                <td data-etiqueta="Matrícula">{{ m.matricula }}</td>
                <td data-etiqueta="Especialidades">{{ m.especialidades.join(', ') || '—' }}</td>
                <td>
                  <button class="boton boton--primario boton--chico" type="button" :disabled="enCurso" @click="darAcceso(m.id, m.nombre_completo)">
                    Dar acceso
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <p v-else class="vacio">No encontramos Médicos para darles acceso.</p>
        </div>
      </Estado>
    </div>
  </section>
</template>