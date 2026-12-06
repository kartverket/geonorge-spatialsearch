# Web image: build the React app (tests run during the build) and serve it with nginx,
# which also proxies /api to the API container.
FROM node:24-alpine3.25 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm test && npm run build

FROM nginx/nginx-unprivileged:1.31.9-alpine3.24
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
