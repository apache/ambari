/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

import React from 'react';
import { Navigate } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import useAuthorizationPolicy from '../hooks/useAuthorizationPolicy';
import { useContext } from 'react';
import { AppContext } from '../store/context';
import useClusterPath from '../hooks/useClusterPath';

interface AdminRouteGuardProps {
  children: React.ReactNode;
}

/**
 * Admin Route Guard - Implements Ember.js ui/app/routes/main.js admin route protection
 * 
 * Ember.js Pattern:
 * if (router.get('loggedIn') && !App.isAuthorized('CLUSTER.TOGGLE_KERBEROS, SERVICE.SET_SERVICE_USERS_GROUPS, CLUSTER.UPGRADE_DOWNGRADE_STACK, CLUSTER.VIEW_STACK_DETAILS')
 *   && !(App.get('upgradeInProgress') || App.get('upgradeHolding'))) {
 *   router.transitionTo('main.dashboard.index');
 * }
 */
export const AdminRouteGuard: React.FC<AdminRouteGuardProps> = ({ children }) => {
  const { isAuthenticated } = useAuth();
  const { isAuthorized } = useAuthorizationPolicy();
  const { upgradeState } = useContext(AppContext);
  const scopedPath = useClusterPath();
  
  // Check if user is authenticated
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }
  
  // Check upgrade states
  const upgradeInProgress = upgradeState === 'IN_PROGRESS';
  const upgradeHolding = upgradeState?.includes('HOLDING') || false;
  
  // Check if user has any admin permissions (matching Ember.js complex check)
  const hasAnyAdminPermission = isAuthorized([
    'HOST.ADD_DELETE_COMPONENTS',
    'CLUSTER.TOGGLE_KERBEROS',
    'SERVICE.SET_SERVICE_USERS_GROUPS',
    'CLUSTER.UPGRADE_DOWNGRADE_STACK',
    'CLUSTER.VIEW_STACK_DETAILS',
    'SERVICE.MANAGE_AUTO_START',
    'CLUSTER.MANAGE_AUTO_START',
  ].join(', '));
  
  // If user doesn't have admin permissions and no upgrade is running, redirect to dashboard
  if (!hasAnyAdminPermission && !upgradeInProgress && !upgradeHolding) {
    return <Navigate to={scopedPath("/main/dashboard/metrics")} replace />;
  }
  
  // User has permission or upgrade is running, allow access
  return <>{children}</>;
};

export default AdminRouteGuard;
