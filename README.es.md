<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <strong>Un cliente de escritorio libre y gratuito para FTP, FTPS y SFTP</strong><br>
  Conecta varios servidores, copia carpetas completas y continúa desde donde lo dejaste.
</p>

<p align="center">
  <a href="https://github.com/anomalyco/blood"><img src="docs/artwork/badges/blood.svg" alt="Escrito en Blood"></a>
  <a href="#tu-primera-transferencia"><img src="docs/artwork/badges/controls.svg" alt="Arrastra y suelta"></a>
  <a href="#la-cola-de-transferencias"><img src="docs/artwork/badges/transfers.svg" alt="De 1 a 128 transferencias simultáneas"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="GNU GPL, solo la versión 3"></a>
</p>

<p align="center">
  <a href="https://github.com/mihawk-99/MiFTP/releases"><strong>Descargar&nbsp;MiFTP</strong></a> &nbsp;·&nbsp;
  <a href="docs/packaging.md#choose-your-download">Qué&nbsp;archivo&nbsp;elegir</a> &nbsp;·&nbsp;
  <a href="#tu-primera-transferencia">Primeros&nbsp;pasos</a> &nbsp;·&nbsp;
  <a href="docs/desktop.md">Guía&nbsp;en&nbsp;inglés</a> &nbsp;·&nbsp;
  <a href="docs/benchmarks.md">Rendimiento</a> &nbsp;·&nbsp;
  <a href="README.md" lang="en">English</a> &nbsp;·&nbsp;
  <a href="README.fr.md" lang="fr">Français</a>
</p>

<a href="docs/progress-es.png">
  <img src="docs/progress-es.png" width="100%" alt="MiFTP copia una carpeta del equipo al servidor. La cola muestra el progreso, la velocidad y el tiempo restante de tres archivos y dos transferencias ya terminadas.">
</a>

## Tu primera transferencia

Tu equipo aparece **a la izquierda** y el servidor **a la derecha**. Para usar MiFTP en español, abre **View → Español**. La próxima vez que abras la aplicación, seguirá en español.

1. **Conecta con el servidor.** Elige FTP, FTPS o SFTP junto al botón **Conectar**. Introduce la dirección, el puerto y los datos de acceso que te dio tu proveedor. Pulsa **Conectar**.
2. **Abre las dos carpetas.** Elige una en **Sitio local** y otra en **Sitio remoto**. Para seleccionar varios archivos, mantén pulsada la tecla <kbd>Ctrl</kbd> mientras haces clic en cada uno. Para seleccionar un intervalo, usa <kbd>Mayús</kbd>.
3. **Arrastra los archivos.** Hacia la derecha los subes al servidor. Hacia la izquierda los descargas. Los originales permanecen en su sitio. También puedes arrastrar archivos desde el explorador de tu equipo hasta **Sitio remoto**.

MiFTP recuerda la última conexión que funcionó. Para guardar más servidores, abre el **Gestor de sitios** con <kbd>Ctrl</kbd> + <kbd>S</kbd>. Puedes elegir las carpetas iniciales y abrir cada conexión en una pestaña distinta.

En FTP y FTPS, **Transferencia → Tipo de transferencia** permite elegir **Binario**, **Auto** o **ASCII**. El modo predeterminado, **Binario**, conserva cada byte. Usa **Auto** para adaptar los saltos de línea de los archivos de texto habituales.

## La cola de transferencias

En la imagen, dos archivos ya están en **Transferencias correctas**. Los otros tres avanzan a ritmos distintos. Puedes seguir explorando ambos paneles mientras se copian.

| Quiero… | Qué hacer |
| --- | --- |
| Encontrar un archivo | Escribe parte de su nombre en **Buscar transferencias**. |
| Pausar solo un archivo | Despliega la carpeta en la cola y pulsa el botón de pausa de esa fila. |
| Continuar tras una interrupción | Vuelve a abrir MiFTP y conecta con la misma cuenta para recuperar las transferencias pendientes. |
| Volver a intentar las que fallaron | Abre **Transferencias fallidas** y elige **Reintentar todo**. |
| Comprobar que la copia es idéntica | Activa **Verificar SHA-256** en los ajustes de transferencia. Si el servidor no puede calcularlo, MiFTP vuelve a leer el archivo remoto. |

MiFTP empieza con un máximo de **16 transferencias simultáneas**. En **Transferencia → Ajustes de transferencia** puedes elegir entre 1 y 128. Con el servidor conectado, pulsa **Buscar ajustes óptimos** para probar la conexión y ajustar los límites.

¿Envías un archivo grande a un servidor SFTP lejano? Con **Transferencias Turbo**, MiFTP puede enviar varias partes del archivo a la vez. En una prueba que simulaba una conexión de 1 Gbit/s con 100 ms de ida y vuelta, enviar 1 GiB llevó **25 segundos**. [Consulta las condiciones y los resultados](docs/sftp-benchmarks.md)

## Copiar entre servidores

Abre cada servidor en su propia pestaña. En el primero, selecciona los archivos remotos y arrástralos a la pestaña de destino. Comprueba la carpeta y pulsa **Copiar**. MiFTP puede transferir los archivos directamente entre servidores FTP compatibles o pasarlos por la memoria de tu equipo. Si el nombre ya existe, selecciona [**Conservar ambos**](docs/server-transfers-es.png) para añadir un número al nombre del archivo o de la carpeta que copias.

## Mantener dos carpetas al día

[Compara las carpetas](docs/sync.md) para saber qué archivos se añadirían o cambiarían. Elige **Solo nuevos** para dejar intactos los que ya existen. Puedes excluir archivos o carpetas y [programar la sincronización](docs/scheduling.md). Deja MiFTP abierto con el servidor conectado en la pestaña activa.

## Preguntas frecuentes

<details>
<summary><strong>¿Puedo importar mis sitios guardados?</strong></summary>

Sí. El Gestor de sitios admite perfiles de MiFTP, FileZilla, RustFXP, Total Commander y archivos de FlashFXP en texto plano. [Marca los sitios que quieras](docs/import-sites-es.png) y elige **Importar**. Las contraseñas quedan fuera de la importación.

</details>

<details>
<summary><strong>¿Qué pasa si ya existe un archivo con el mismo nombre?</strong></summary>

En una subida o descarga, elige **Conservar ambos** para guardar una copia con otro nombre u **Omitir existentes** para dejar el archivo intacto. Usa **Reemplazar** solo si quieres sobrescribirlo. En **Ajustes de transferencia → Reglas** puedes guardar tus preferencias.

</details>

<details>
<summary><strong>¿Cómo uso el teclado o un lector de pantalla?</strong></summary>

Pulsa <kbd>F6</kbd> para cambiar de panel y <kbd>F1</kbd> para ver los atajos. Escribe las primeras letras de un nombre para seleccionarlo. Repite una letra para pasar al siguiente nombre que empieza por ella. Activa **Ver → Lector de pantalla** para compartir el foco y la selección con tu herramienta de accesibilidad. [Compatibilidad por plataforma](docs/desktop.md#screen-readers)

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md#work-with-files">Atajos de teclado</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Informar de un problema</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Ilustraciones</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a> &nbsp;·&nbsp; <a href="https://x.com/Mihawk9_9">@Mihawk9_9</a>
</p>
