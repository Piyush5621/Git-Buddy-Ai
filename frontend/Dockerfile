FROM node:22.15.0-alpine3.21
WORKDIR /app
COPY package*.json ./
RUN npm ci && chown -R node:node /app
COPY --chown=node:node . .
USER node
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
