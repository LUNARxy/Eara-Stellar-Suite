const { defineConfig } = require('@vue/cli-service')
const NodePolyfillPlugin = require("node-polyfill-webpack-plugin")
const CopyWebpackPlugin = require('copy-webpack-plugin')
const path = require('path')
const { buildCsp } = require('./csp.config')

const isDev = process.env.NODE_ENV === 'development'

const outputBaseDir = isDev
    ? `dist/earastellaradmin/`
    : 'dist'

const outputCopyTarget = isDev
    ? path.resolve(__dirname, `dist/earastellaradmin/earastellar`)
    : path.resolve(__dirname, `dist/earastellar`)

// Vue CLI exposes VUE_APP_* to `public/index.html` as template parameters
// (`resolveClientEnv`), so the policy reaches the `<meta>` tag from here.
process.env.VUE_APP_CSP = buildCsp()

module.exports = defineConfig({
  filenameHashing: true,

  // Task 12.6: `no-sensitive-logging` lives in `eslint-rules/` so the policy
  // ships with the app instead of an extra dependency. `yarn lint` loads it
  // with `--rulesdir`; the build-time lint (eslint-webpack-plugin) needs the
  // same list, otherwise every file fails with "Definition for rule ... was not
  // found".
  chainWebpack: (config) => {
    if (!config.plugins.has('eslint')) {
      return
    }
    config.plugin('eslint').tap((args) => {
      args[0] = {...args[0], rulePaths: [path.resolve(__dirname, 'eslint-rules')]}
      return args
    })
  },

  publicPath: isDev
      ? `/earastellaradmin/`
      : `/`,

  outputDir: outputBaseDir,

  transpileDependencies: true,
  productionSourceMap: false,

  configureWebpack: {
    plugins: [
      new NodePolyfillPlugin(),

      new CopyWebpackPlugin({
        patterns: [
          {
            from: path.resolve(__dirname, `static/earastellar`),
            to: outputCopyTarget,
            noErrorOnMissing: true
          }
        ]
      })
    ],
    output: {
      filename: 'js/[name].[chunkhash].js'
    }
  }
})
