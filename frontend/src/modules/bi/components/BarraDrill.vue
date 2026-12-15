<script setup lang="ts">
/** Breadcrumb del drill down + el gráfico (slot) + accesos a cada barra para bajar un nivel (además del clic
 *  sobre la barra, para teclado y lectores de pantalla). */
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'

defineProps<{ migas: string[]; opciones?: { texto: string; valor: string }[]; textoBajar?: string }>()
const emit = defineEmits<{ subir: [nivel: number]; bajar: [valor: string] }>()
</script>

<template>
  <div class="grid gap-3">
    <Breadcrumb v-if="migas.length > 1">
      <BreadcrumbList>
        <template v-for="(m, i) in migas" :key="i">
          <BreadcrumbItem>
            <BreadcrumbPage v-if="i === migas.length - 1">{{ m }}</BreadcrumbPage>
            <BreadcrumbLink v-else as-child>
              <button type="button" class="hover:text-foreground underline-offset-4 hover:underline" @click="emit('subir', i)">
                {{ m }}
              </button>
            </BreadcrumbLink>
          </BreadcrumbItem>
          <BreadcrumbSeparator v-if="i < migas.length - 1" />
        </template>
      </BreadcrumbList>
    </Breadcrumb>
    <slot />
    <div v-if="opciones?.length" class="text-muted-foreground flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
      <span>{{ textoBajar ?? 'Abrir:' }}</span>
      <button
        v-for="o in opciones"
        :key="o.valor"
        type="button"
        class="border-border text-foreground hover:bg-accent rounded-md border px-2 py-0.5"
        :data-bajar="o.valor"
        @click="emit('bajar', o.valor)"
      >
        {{ o.texto }}
      </button>
    </div>
  </div>
</template>
