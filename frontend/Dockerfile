FROM node:22.23.5-alpine3.24 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
# Copy sources by name so a host node_modules never enters the image.
COPY index.html tsconfig.json vite.config.ts eslint.config.js ./
COPY src ./src
RUN npm run build

FROM nginx:1.30.8-alpine3.24
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
