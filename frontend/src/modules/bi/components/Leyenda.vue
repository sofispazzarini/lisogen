<script setup lang="ts">
defineProps<{ items: { nombre: string; color: string }[] }>()
</script>

<template>
  <ul class="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Referencias">
    <li v-for="i in items" :key="i.nombre" class="inline-flex items-center gap-1.5">
      <span class="inline-block size-2.5 rounded-xs" :style="{ background: i.color }"></span>{{ i.nombre }}
    </li>
  </ul>
</template>
