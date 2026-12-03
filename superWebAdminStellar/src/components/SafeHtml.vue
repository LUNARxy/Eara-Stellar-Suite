<template>
  <component :is="tag" v-html="clean"></component>
</template>

<script lang="ts">
/**
 * The single place CMS markup is turned into DOM (OpenSpec 11.3).
 *
 * `v-html` appears here and nowhere else in the app, and its value is always
 * the output of DOMPurify with the strict allowlist in
 * `@/services/sanitizeHtml`. Attributes such as `class` fall through to the
 * rendered element, so call sites keep their styling.
 */
import { Options, Vue } from 'vue-class-component'
import { sanitizeCmsHtml } from '@/services/sanitizeHtml'

@Options({
  props: {
    html: { type: [String, Object], default: '' },
    tag: { type: String, default: 'div' }
  }
})
export default class SafeHtml extends Vue {
  html
  tag

  get clean(): string {
    return sanitizeCmsHtml(this.html as string)
  }
}
</script>
