# ==========================================
# Stage 1: Dependencies + source
# ==========================================

FROM node:22-alpine AS deps

WORKDIR /app

# Copy package files
COPY package*.json ./

# Configure npm to handle slow networks
RUN npm config set fetch-retries 5 \
    && npm config set fetch-retry-factor 2 \
    && npm config set fetch-retry-mintimeout 20000 \
    && npm config set fetch-retry-maxtimeout 120000 \
    && npm config set fetch-timeout 300000

# Install dependencies
RUN if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
    else \
        npm install --no-audit --no-fund; \
    fi

# Copy application source
COPY . .


# ==========================================
# Stage 2: Development
# ==========================================

FROM deps AS dev

EXPOSE 3001

CMD ["npm", "start"]


# ==========================================
# Stage 3: Production React build
# ==========================================

FROM deps AS build

ARG REACT_APP_API_URL=/api

ENV REACT_APP_API_URL=$REACT_APP_API_URL

RUN npm run build


# ==========================================
# Stage 4: Production NGINX server
# ==========================================

FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf

COPY security-headers.conf /etc/nginx/security-headers.conf

COPY --from=build /app/build /usr/share/nginx/html

EXPOSE 80
